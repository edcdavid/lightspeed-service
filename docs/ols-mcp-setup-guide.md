# OLS + MCP Server Setup Guide

This guide covers the end-to-end workflow for building and deploying a customized
OpenShift Lightspeed (OLS) with MCP server integration on an OpenShift cluster with
Advanced Cluster Management (ACM). It uses a real hub cluster deployment as the
reference throughout.

The lab environment (hub cluster + managed SNO cluster) was deployed using the
[5G RAN RDS Deployments on OpenShift](https://labs.sysdeseng.com/5g-ran-deployments-on-ocp-lab/4.20/lab-environment-ansible.html)
Ansible role, which provisions a compact OpenShift hub with ACM, a Single Node
OpenShift managed cluster, and supporting infrastructure (Gitea, disconnected
registry, etc.) on a RHEL 9 hypervisor.

**Reference environment:**

| Component | Value |
|-----------|-------|
| Hub cluster API | `api.hub.5g-deployment.lab:6443` |
| Managed cluster | `sno-abi` |
| OLS namespace | `openshift-lightspeed` |
| OLS operator version | `lightspeed-operator.v1.0.9` |
| LLM provider | OpenAI (`gpt-5.2`) |
| MCP servers | `openshift-mcp-server`, `git-mcp-server` |
| Internal registry | `default-route-openshift-image-registry.apps.hub.5g-deployment.lab` |

## Prerequisites

- `oc` CLI authenticated to the hub cluster
- `podman` for container builds
- Go 1.25+ (for building the MCP server)
- Python 3.11+ (for building OLS)
- Access to the OpenShift internal image registry

---

## 1. Clone and Build OLS

### 1.1 Clone the repositories

```bash
git clone https://github.com/openshift/lightspeed-service.git
git clone https://github.com/openshift/lightspeed-operator.git
cd lightspeed-service
```

### 1.2 Build the OLS service image

```bash
podman build -f Containerfile -t lightspeed-service-api:latest .
```

### 1.3 Build the operator image

```bash
cd ../lightspeed-operator
podman build -f Dockerfile -t lightspeed-operator:latest .
```

### 1.4 Push images to the internal registry

Authenticate and push both images:

```bash
REGISTRY="default-route-openshift-image-registry.apps.hub.5g-deployment.lab"

podman login --tls-verify=false -u $(oc whoami) -p $(oc whoami -t) "$REGISTRY"

podman push --tls-verify=false \
  lightspeed-service-api:latest \
  ${REGISTRY}/openshift-lightspeed/lightspeed-service-api:latest

podman push --tls-verify=false \
  lightspeed-operator:latest \
  ${REGISTRY}/openshift-lightspeed/lightspeed-operator:latest
```

### 1.5 Patch the CSV to use custom images

The OLM operator reconciles the `lightspeed-app-server` deployment from the
ClusterServiceVersion (CSV). If you only patch the deployment, OLM reverts it.
Patch the CSV instead:

```bash
CSV_NAME="lightspeed-operator.v1.0.9"
INTERNAL_REG="image-registry.openshift-image-registry.svc:5000/openshift-lightspeed"

oc patch csv ${CSV_NAME} -n openshift-lightspeed --type=json -p "[
  {\"op\": \"replace\",
   \"path\": \"/spec/install/spec/deployments/0/spec/template/spec/containers/0/image\",
   \"value\": \"${INTERNAL_REG}/lightspeed-operator:latest\"},
  {\"op\": \"replace\",
   \"path\": \"/spec/install/spec/deployments/0/spec/template/spec/containers/0/args\",
   \"value\": $(oc get csv ${CSV_NAME} -n openshift-lightspeed \
     -o jsonpath='{.spec.install.spec.deployments[0].spec.template.spec.containers[0].args}' \
     | sed \"s|registry.redhat.io/openshift-lightspeed/lightspeed-service-api-rhel9@sha256:[a-f0-9]*|${INTERNAL_REG}/lightspeed-service-api:latest|g\")}
]"
```

After patching, restart the operator so it reconciles the app server with the new
image:

```bash
oc rollout restart deployment/lightspeed-operator-controller-manager -n openshift-lightspeed
oc rollout status deployment/lightspeed-operator-controller-manager -n openshift-lightspeed --timeout=60s
oc rollout status deployment/lightspeed-app-server -n openshift-lightspeed --timeout=120s
```

### 1.6 Fix: operator imagestream access

The operator's reconcile loop always attempts to manage `ImageStream` resources (used
by the RAG feature to track and auto-update retrieval-augmented generation data images).
The default RBAC does not grant this permission, so the operator logs will show
`imagestreams.image.openshift.io is forbidden`. Apply this fix:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: lightspeed-operator-imagestream-access
rules:
  - apiGroups: ["image.openshift.io"]
    resources: ["imagestreams"]
    verbs: ["get", "list", "watch", "create", "update", "patch", "delete"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: lightspeed-operator-imagestream-access
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: lightspeed-operator-imagestream-access
subjects:
  - kind: ServiceAccount
    name: lightspeed-operator-controller-manager
    namespace: openshift-lightspeed
```

### 1.7 Verify

```bash
oc get deployment -n openshift-lightspeed -o custom-columns='NAME:.metadata.name,IMAGE:.spec.template.spec.containers[0].image'
```

Expected output:

```
NAME                                     IMAGE
lightspeed-app-server                    image-registry.openshift-image-registry.svc:5000/openshift-lightspeed/lightspeed-service-api:latest
lightspeed-operator-controller-manager   image-registry.openshift-image-registry.svc:5000/openshift-lightspeed/lightspeed-operator:latest
...
```

---

## 2. Modify MAX_ITERATIONS

### What it controls

`MAX_ITERATIONS` in `ols/constants.py` (line 48) controls how many tool-calling
rounds the LLM agent can perform per conversation turn. It is passed as `max_rounds`
to `iterate_with_tools()` in `ols/src/query_helpers/docs_summarizer.py` (line 610).

The default upstream value is `5`. For complex MCP diagnostics (e.g., tracing an ACM
policy violation through to OLM subscription health on a managed cluster), 10-30+
tool calls are common, requiring a higher value.

[Permalink to MAX_ITERATIONS](https://github.com/openshift/lightspeed-service/blob/f9fe53c505ffc5b31113ceac57286066f2fe29ae/ols/constants.py#L48)

### Change the value

Edit `ols/constants.py`:

```python
MAX_ITERATIONS = 30
```

### Rebuild, push, and restart

```bash
cd lightspeed-service
podman build -f Containerfile -t lightspeed-service-api:latest .

REGISTRY="default-route-openshift-image-registry.apps.hub.5g-deployment.lab"
podman login --tls-verify=false -u $(oc whoami) -p $(oc whoami -t) "$REGISTRY"
podman push --tls-verify=false \
  lightspeed-service-api:latest \
  ${REGISTRY}/openshift-lightspeed/lightspeed-service-api:latest

oc rollout restart deployment/lightspeed-app-server -n openshift-lightspeed
oc rollout status deployment/lightspeed-app-server -n openshift-lightspeed --timeout=120s
```

### Verify

```bash
oc exec deployment/lightspeed-app-server -c lightspeed-service-api \
  -n openshift-lightspeed -- grep MAX_ITERATIONS /app-root/ols/constants.py
```

### Trade-offs

| MAX_ITERATIONS | Token cost per turn | Latency | Use case |
|----------------|---------------------|---------|----------|
| 5 (default) | ~2-5k tokens | 5-15s | Simple Q&A, single-tool lookups |
| 15 | ~10-25k tokens | 30-60s | Multi-resource inspection |
| 30 | ~25-40k+ tokens | 1-3 min | Full ACM policy diagnosis across clusters |

---

## 3. Configure Multiple MCP Servers

MCP servers are configured in the `OLSConfig` Custom Resource. The operator generates
the `olsconfig.yaml` ConfigMap from it.

### 3.1 Enable the MCP feature gate

The `MCPServer` feature gate must be enabled:

```yaml
spec:
  featureGates:
    - MCPServer
```

### 3.2 OLSConfig CR schema for MCP servers

Each server entry uses the flattened schema (not the old nested `streamableHTTP`
format):

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes | Unique identifier for the server |
| `url` | Yes | HTTP endpoint (streamable HTTP transport) |
| `timeout` | No | Request timeout in seconds (default: 5) |
| `headers` | No | Array of `MCPHeader` objects |

Each `MCPHeader` has:

| Field | Description |
|-------|-------------|
| `name` | Header name (e.g. `Authorization`) |
| `valueFrom.type` | `kubernetes` (forwards the user's k8s bearer token) |

### 3.3 Reference: real OLSConfig with two MCP servers

This is the actual configuration running on the hub cluster:

```yaml
apiVersion: ols.openshift.io/v1alpha1
kind: OLSConfig
metadata:
  name: cluster
spec:
  featureGates:
    - MCPServer
  llm:
    providers:
      - name: open_ai
        type: openai
        url: https://api.openai.com/v1
        credentialsSecretRef:
          name: openai-api-keys
        models:
          - name: gpt-5.2
  mcpServers:
    - name: openshift-mcp-server
      url: http://kubernetes-mcp-server.openshift-lightspeed.svc:8080/mcp
      timeout: 60
      headers:
        - name: Authorization
          valueFrom:
            type: kubernetes
    - name: git-mcp-server
      url: http://git-mcp-server.openshift-lightspeed.svc:8080/mcp
      timeout: 60
  ols:
    defaultProvider: open_ai
    defaultModel: gpt-5.2
    logLevel: DEBUG
    deployment:
      api:
        replicas: 1
```

### 3.4 Add or remove an MCP server

Add a server with `oc patch`:

```bash
oc patch olsconfig cluster -n openshift-lightspeed --type=json -p '[
  {"op": "add", "path": "/spec/mcpServers/-", "value": {
    "name": "git-mcp-server",
    "timeout": 60,
    "url": "http://git-mcp-server.openshift-lightspeed.svc:8080/mcp"
  }}
]'
```

The operator reconciles and restarts the app server automatically.

### 3.5 Generated olsconfig.yaml

The operator produces this ConfigMap from the CR above:

```yaml
mcp_servers:
  - name: openshift-mcp-server
    url: http://kubernetes-mcp-server.openshift-lightspeed.svc:8080/mcp
    timeout: 60
    headers:
      Authorization: kubernetes
  - name: git-mcp-server
    url: http://git-mcp-server.openshift-lightspeed.svc:8080/mcp
    timeout: 60
```

Inspect it with:

```bash
oc get cm olsconfig -n openshift-lightspeed -o jsonpath='{.data.olsconfig\.yaml}'
```

### 3.6 Authorization header behavior

When `headers.Authorization` is set to `kubernetes` (via `valueFrom.type: kubernetes`),
OLS forwards the authenticated user's Kubernetes bearer token from the incoming
request to the MCP server. This allows the MCP server to act on behalf of the user
against the cluster, respecting RBAC.

When no `Authorization` header is configured (as with `git-mcp-server`), the MCP
server handles requests without forwarding any token.

---

## 4. Enable ACM Cluster Provider in openshift-mcp-server

The ACM **cluster provider strategy** discovers all clusters managed by Red Hat
Advanced Cluster Management and adds a `cluster` parameter to every tool exposed
by the MCP server. This lets the agent target the hub or any managed cluster
(e.g. `local-cluster`, `sno-abi`) from a single MCP server instance, with
requests proxied to managed clusters through the ACM cluster-proxy-addon.

### 4.1 Clone and patch

The ACM cluster provider implementation is included in the codebase. The runtime
registration works correctly -- `pkg/kubernetes/provider_acm_hub.go` contains an
`init()` function that calls `RegisterProvider("acm", ...)` and
`RegisterProvider("acm-kubeconfig", ...)`, adding both strategies to a global
provider registry.

However, the strategy **validation** in `pkg/kubernetes-mcp-server/cmd/root.go`
uses a hardcoded list instead of the dynamic registry:

```go
validStrategies := []string{api.ClusterProviderKubeConfig, api.ClusterProviderInCluster, api.ClusterProviderKcp, api.ClusterProviderDisabled}
```

This means `"acm"` is rejected at startup even though the provider is registered.
This affects both `upstream/main` (containers/kubernetes-mcp-server) and
`downstream/main` (openshift/openshift-mcp-server).

#### Required patch: enable ACM in strategy validation

Clone the repo and apply the fix:

```bash
git clone https://github.com/openshift/openshift-mcp-server.git
cd openshift-mcp-server
git checkout main
```

Edit `pkg/kubernetes-mcp-server/cmd/root.go` -- replace the hardcoded list with
the dynamic registry lookup:

```go
// Before (line ~285):
validStrategies := []string{api.ClusterProviderKubeConfig, api.ClusterProviderInCluster, api.ClusterProviderKcp, api.ClusterProviderDisabled}

// After:
validStrategies := kubernetes.GetRegisteredStrategies()
```

This makes the validation use the same registry that `init()` populates, so
`"acm"` and `"acm-kubeconfig"` (and any future providers) are automatically
accepted.

#### Optional patch: relax downstream defaults

The downstream repository also ships with restrictive build-time defaults in
`pkg/config/config_default_overrides.go`:

```go
func defaultOverrides() StaticConfig {
    return StaticConfig{
        ReadOnly: true,
        Toolsets: []string{"core", "config"},
    }
}
```

These defaults restrict the server to read-only mode with only the `core` and
`config` toolsets. They can be overridden at runtime via the ConfigMap (see 4.2),
but if you prefer the binary to default to read-write with additional toolsets,
patch the file:

```go
func defaultOverrides() StaticConfig {
    return StaticConfig{
        ReadOnly: false,
        Toolsets: []string{"core", "config", "helm", "openshift"},
    }
}
```

> **Note:** This second patch is optional. The ConfigMap `config.toml`
> (Section 4.2) takes precedence over compiled defaults. If your ConfigMap
> explicitly sets `read_only = false` and the desired `toolsets`, the binary
> defaults do not matter.

### 4.1.1 Build and push

Build the container image:

```bash
podman build -f Dockerfile -t openshift-mcp-server:patched .
```

Push to the internal registry:

```bash
REGISTRY="default-route-openshift-image-registry.apps.hub.5g-deployment.lab"
podman login --tls-verify=false -u $(oc whoami) -p $(oc whoami -t) "$REGISTRY"
podman push --tls-verify=false \
  openshift-mcp-server:patched \
  ${REGISTRY}/openshift-lightspeed/openshift-mcp-server:patched
```

### 4.2 Create the ConfigMap

This is the actual `config.toml` running on the hub:

```bash
oc create configmap kubernetes-mcp-server \
  -n openshift-lightspeed \
  --from-literal=config.toml='
cluster_provider_strategy = "acm"
port = "8080"
read_only = false
toolsets = ["core", "config", "helm", "openshift"]

[cluster_provider_configs]
  [cluster_provider_configs.acm]
    cluster_proxy_addon_skip_tls_verify = true
' --dry-run=client -o yaml | oc apply -f -
```

Key fields:

| Field | Description |
|-------|-------------|
| `cluster_provider_strategy` | Set to `"acm"` to enable ACM hub discovery |
| `toolsets` | Which tool groups to enable (`core`, `config`, `helm`, `openshift`, `kubevirt`, `observability`) |
| `cluster_proxy_addon_skip_tls_verify` | Skip TLS verification for the ACM cluster-proxy-addon |

### 4.3 Deploy the MCP server

Create the Deployment and Service:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: kubernetes-mcp-server
  namespace: openshift-lightspeed
  labels:
    app.kubernetes.io/name: kubernetes-mcp-server
    app.kubernetes.io/instance: kubernetes-mcp-server
spec:
  replicas: 1
  selector:
    matchLabels:
      app.kubernetes.io/name: kubernetes-mcp-server
      app.kubernetes.io/instance: kubernetes-mcp-server
  template:
    metadata:
      labels:
        app.kubernetes.io/name: kubernetes-mcp-server
        app.kubernetes.io/instance: kubernetes-mcp-server
    spec:
      serviceAccountName: kubernetes-mcp-server
      containers:
        - name: kubernetes-mcp-server
          image: image-registry.openshift-image-registry.svc:5000/openshift-lightspeed/openshift-mcp-server:patched
          args:
            - --config
            - /etc/kubernetes-mcp-server/config.toml
          ports:
            - containerPort: 8080
          volumeMounts:
            - name: config
              mountPath: /etc/kubernetes-mcp-server
      volumes:
        - name: config
          configMap:
            name: kubernetes-mcp-server
---
apiVersion: v1
kind: Service
metadata:
  name: kubernetes-mcp-server
  namespace: openshift-lightspeed
spec:
  selector:
    app.kubernetes.io/name: kubernetes-mcp-server
    app.kubernetes.io/instance: kubernetes-mcp-server
  ports:
    - port: 8080
      targetPort: 8080
```

### 4.4 How ACM cluster discovery works

When `cluster_provider_strategy = "acm"`, the MCP server:

1. Detects that it is running on an ACM hub by looking for ACM CRDs
2. Watches `ManagedCluster` resources to discover all managed clusters
3. Adds a `cluster` enum parameter to every tool (e.g. `["local-cluster", "sno-abi"]`)
4. Proxies requests to managed clusters via the ACM cluster-proxy-addon

On the reference cluster, the tools expose `cluster` with values `local-cluster`
(the hub) and `sno-abi` (the managed SNO cluster).

### 4.5 Enable the cluster-proxy-addon

The ACM cluster provider proxies requests to managed clusters through the
**cluster-proxy-addon**. This addon must be enabled on the `MultiClusterEngine`
and installed on each managed cluster before the MCP server can reach them.

#### 4.5.1 Enable on the MultiClusterEngine

Verify the `cluster-proxy-addon` component is enabled:

```bash
oc get multiclusterengine multiclusterengine \
  -o jsonpath='{range .spec.overrides.components[*]}{.name}: {.enabled}{"\n"}{end}' \
  | grep cluster-proxy-addon
```

Expected output:

```
cluster-proxy-addon: true
```

If it shows `false`, enable it:

```bash
oc patch multiclusterengine multiclusterengine --type=merge -p '
  {"spec":{"overrides":{"components":[{"name":"cluster-proxy-addon","enabled":true}]}}}'
```

Once enabled, the MCE operator deploys the `cluster-proxy-addon-manager` and
`cluster-proxy-addon-user` components in the `multicluster-engine` namespace,
and creates a `ClusterManagementAddOn` named `cluster-proxy` with a global
install strategy that automatically deploys the addon agent to all managed
clusters.

#### 4.5.2 Verify the addon is running on managed clusters

The `ClusterManagementAddOn` uses a global placement, so the `cluster-proxy`
`ManagedClusterAddOn` is automatically created in each managed cluster namespace:

```bash
oc get managedclusteraddon -A | grep cluster-proxy
```

Expected output (one row per managed cluster):

```
local-cluster   cluster-proxy   True
sno-abi         cluster-proxy   True
```

The `Available=True` column confirms the proxy agent is running on that cluster.

To inspect a specific cluster:

```bash
oc get managedclusteraddon cluster-proxy -n sno-abi -o jsonpath='{.status.conditions[?(@.type=="Available")]}'
```

#### 4.5.3 Hub-side services and route

The addon exposes two components on the hub:

| Component | Namespace | Purpose |
|-----------|-----------|---------|
| `cluster-proxy-addon-manager` | `multicluster-engine` | Manages addon lifecycle across clusters |
| `cluster-proxy-addon-user` | `multicluster-engine` | Proxy endpoint that tunnels requests to managed clusters |

The user-facing proxy is exposed as a Service on port `9092` and an OpenShift
Route:

```bash
oc get route cluster-proxy-addon-user -n multicluster-engine
```

```
NAME                       HOST/PORT                                       SERVICES                   PORT        TERMINATION
cluster-proxy-addon-user   cluster-proxy-user.apps.hub.5g-deployment.lab   cluster-proxy-addon-user   user-port   reencrypt/Redirect
```

When the MCP server runs in-cluster (strategy `acm`), it auto-discovers the
`cluster-proxy-addon-user` service endpoint. You only need to set
`cluster_proxy_addon_host` in `config.toml` if you want to override the
auto-discovered address.

#### 4.5.4 Troubleshooting

If the MCP server fails to reach a managed cluster, check:

```bash
# Addon status on the target cluster
oc get managedclusteraddon cluster-proxy -n <cluster-name> -o yaml

# Proxy pods on the hub
oc get pods -n multicluster-engine | grep cluster-proxy

# Proxy agent on the managed cluster (requires managed cluster access)
oc get pods -n open-cluster-management-agent-addon --context <managed-cluster>
```

---

## 5. Deploy the Git MCP Server

The git-mcp-server is a custom Python MCP server that gives OLS the ability to clone,
browse, edit, and push Git repositories. It wraps the official `mcp-server-git`
library and adds file-management and push tools over streamable HTTP transport.

Repository: <https://github.com/edcdavid/git-mcp-server>

### 5.1 Available tools

| Tool | Description |
|------|-------------|
| `git_clone` | Clone a repository from a remote URL (supports `username`/`password` for HTTP auth) |
| `git_list_repos` | List all repositories currently cloned in the workspace |
| `git_list_files` | List files in a repository (optionally filtered by path/pattern) |
| `git_read_file` | Read a file from a cloned repository |
| `git_search_files` | Search file contents with regex |
| `git_write_file` | Write/overwrite a file in a cloned repository |
| `git_edit_file` | Find-and-replace edit within a file |
| `git_push` | Push committed changes to the remote (with embedded HTTP credentials) |
| `git_status` | Show working tree status |
| `git_diff_unstaged` | Show unstaged changes |
| `git_diff_staged` | Show staged changes |
| `git_diff` | Show differences between branches/commits |
| `git_commit` | Commit staged changes |
| `git_add` | Stage files |
| `git_reset` | Unstage all staged changes |
| `git_log` | Show commit history |
| `git_create_branch` | Create a new branch |
| `git_checkout` | Switch branches |
| `git_show` | Show commit contents |
| `git_branch` | List branches |

### 5.2 Clone and build the image

```bash
git clone https://github.com/edcdavid/git-mcp-server.git
cd git-mcp-server

podman build -t git-mcp-server:latest .
```

The Dockerfile is minimal:

```dockerfile
FROM python:3.12-slim-bookworm

RUN apt-get update && \
    apt-get install -y --no-install-recommends git && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    mcp-server-git \
    "mcp[cli]>=1.8.0" \
    uvicorn \
    starlette

WORKDIR /app
COPY server.py .
RUN mkdir -p /repos

EXPOSE 8080
ENTRYPOINT ["python", "server.py"]
```

### 5.3 Push to the internal registry

```bash
REGISTRY="default-route-openshift-image-registry.apps.hub.5g-deployment.lab"
podman login --tls-verify=false -u $(oc whoami) -p $(oc whoami -t) "$REGISTRY"
podman push --tls-verify=false \
  git-mcp-server:latest \
  ${REGISTRY}/openshift-lightspeed/git-mcp-server:latest
```

### 5.4 Deploy to OpenShift

Apply the Deployment and Service from `k8s/deployment.yaml`:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: git-mcp-server
  namespace: openshift-lightspeed
  labels:
    app: git-mcp-server
spec:
  replicas: 1
  selector:
    matchLabels:
      app: git-mcp-server
  template:
    metadata:
      labels:
        app: git-mcp-server
    spec:
      containers:
        - name: git-mcp-server
          image: image-registry.openshift-image-registry.svc:5000/openshift-lightspeed/git-mcp-server:latest
          ports:
            - containerPort: 8080
              name: http
          env:
            - name: REPOS_DIR
              value: /repos
          volumeMounts:
            - name: repos
              mountPath: /repos
          resources:
            requests:
              cpu: 100m
              memory: 128Mi
            limits:
              cpu: 500m
              memory: 512Mi
          readinessProbe:
            httpGet:
              path: /healthz
              port: 8080
            initialDelaySeconds: 5
            periodSeconds: 10
          livenessProbe:
            httpGet:
              path: /healthz
              port: 8080
            initialDelaySeconds: 10
            periodSeconds: 30
      volumes:
        - name: repos
          emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: git-mcp-server
  namespace: openshift-lightspeed
spec:
  selector:
    app: git-mcp-server
  ports:
    - port: 8080
      targetPort: http
      name: http
```

Apply it:

```bash
oc apply -f k8s/deployment.yaml
oc rollout status deployment/git-mcp-server -n openshift-lightspeed --timeout=60s
```

### 5.5 Register in OLSConfig

Add the git-mcp-server to the `OLSConfig` CR (no `Authorization` header needed since
it does not interact with the Kubernetes API):

```bash
oc patch olsconfig cluster -n openshift-lightspeed --type=json -p '[
  {"op": "add", "path": "/spec/mcpServers/-", "value": {
    "name": "git-mcp-server",
    "timeout": 60,
    "url": "http://git-mcp-server.openshift-lightspeed.svc:8080/mcp"
  }}
]'
```

The operator reconciles and restarts OLS automatically.

### 5.6 Storage and lifecycle

Cloned repositories are stored on an `emptyDir` volume at `/repos`. This means:

- Repos are lost when the pod restarts -- the LLM must `git_clone` again.
- For persistent storage, replace the `emptyDir` with a PVC.
- The `git_push` tool embeds credentials directly into the remote URL for
  non-interactive authentication (HTTP/HTTPS remotes only).

### 5.7 Verify

```bash
oc get deployment git-mcp-server -n openshift-lightspeed
oc logs deployment/git-mcp-server -n openshift-lightspeed --tail=10
```

The logs should show:

```
INFO: Started server process
INFO: Uvicorn running on http://0.0.0.0:8080
```

---

## 6. Configure RBAC for Hub and Managed Clusters

The MCP server's ServiceAccount needs Kubernetes RBAC permissions to interact with
clusters. With ACM, there are two layers: hub RBAC and managed cluster RBAC.

### 6.1 ServiceAccount

The MCP server runs under the `kubernetes-mcp-server` ServiceAccount in the
`openshift-lightspeed` namespace. Create it if it doesn't exist:

```bash
oc create serviceaccount kubernetes-mcp-server -n openshift-lightspeed
```

### 6.2 Hub cluster RBAC

The hub ClusterRole grants permissions for ACM cluster discovery, OLM resources,
core Kubernetes resources, and GitOps resources. This is the actual ClusterRole
running on the hub:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: kubernetes-mcp-server-acm-managed-clusters
rules:
  # ACM cluster discovery
  - apiGroups: ["cluster.open-cluster-management.io"]
    resources: ["managedclusters"]
    verbs: ["list", "watch"]
  # OLM operator resources
  - apiGroups: ["operators.coreos.com"]
    resources: ["subscriptions", "clusterserviceversions", "installplans", "catalogsources"]
    verbs: ["get", "list", "watch"]
  # Core workload resources
  - apiGroups: ["apps"]
    resources: ["deployments", "replicasets"]
    verbs: ["get", "list", "watch"]
  - apiGroups: [""]
    resources: ["pods", "events", "configmaps", "services"]
    verbs: ["get", "list", "watch"]
  # GitOps / ArgoCD resources
  - apiGroups: ["argoproj.io"]
    resources: ["applications", "applicationsets", "appprojects"]
    verbs: ["get", "list", "watch"]
  # ACM policies
  - apiGroups: ["policy.open-cluster-management.io"]
    resources: ["policies"]
    verbs: ["get", "list", "watch"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: kubernetes-mcp-server-acm-managed-clusters
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: kubernetes-mcp-server-acm-managed-clusters
subjects:
  - kind: ServiceAccount
    name: kubernetes-mcp-server
    namespace: openshift-lightspeed
```

Add the built-in `view` ClusterRole for general read access on the hub:

```bash
oc create clusterrolebinding kubernetes-mcp-server-view \
  --clusterrole=view \
  --serviceaccount=openshift-lightspeed:kubernetes-mcp-server
```

### 6.3 Managed cluster RBAC via ManifestWork

When the MCP server proxies requests to a managed cluster through ACM, the user's
identity on the managed cluster is
`cluster:hub:system:serviceaccount:<namespace>:<sa-name>`. You must create RBAC on
each managed cluster for this identity.

Use **ManifestWork** to push RBAC from the hub -- no direct access to managed clusters
required.

This is the actual ManifestWork deployed on the hub for the `sno-abi` managed cluster:

```yaml
apiVersion: work.open-cluster-management.io/v1
kind: ManifestWork
metadata:
  name: kubernetes-mcp-server-rbac
  namespace: sno-abi
spec:
  workload:
    manifests:
      - apiVersion: rbac.authorization.k8s.io/v1
        kind: ClusterRole
        metadata:
          name: kubernetes-mcp-server-hub-proxy
        rules:
          - apiGroups: ["operators.coreos.com"]
            resources: ["subscriptions", "clusterserviceversions", "installplans", "catalogsources"]
            verbs: ["get", "list", "watch"]
          - apiGroups: ["apps"]
            resources: ["deployments", "replicasets"]
            verbs: ["get", "list", "watch"]
          - apiGroups: [""]
            resources: ["pods", "events", "configmaps", "services", "namespaces"]
            verbs: ["get", "list", "watch"]
          - apiGroups: ["policy.open-cluster-management.io"]
            resources: ["policies"]
            verbs: ["get", "list", "watch"]
          - apiGroups: ["argoproj.io"]
            resources: ["applications", "applicationsets", "appprojects"]
            verbs: ["get", "list", "watch"]
      - apiVersion: rbac.authorization.k8s.io/v1
        kind: ClusterRoleBinding
        metadata:
          name: kubernetes-mcp-server-hub-proxy
        roleRef:
          apiGroup: rbac.authorization.k8s.io
          kind: ClusterRole
          name: kubernetes-mcp-server-hub-proxy
        subjects:
          - apiGroup: rbac.authorization.k8s.io
            kind: User
            name: cluster:hub:system:serviceaccount:openshift-lightspeed:kubernetes-mcp-server
```

Apply it:

```bash
oc apply -f manifestwork-rbac.yaml
```

Verify deployment to the managed cluster:

```bash
oc get manifestwork kubernetes-mcp-server-rbac -n sno-abi \
  -o jsonpath='{.status.conditions[?(@.type=="Applied")].status}'
# Should return: True
```

### 5.4 Deploy to multiple managed clusters

Create a ManifestWork in each managed cluster's namespace:

```bash
for CLUSTER in sno-abi sno-west sno-staging; do
  sed "s/namespace: sno-abi/namespace: $CLUSTER/" manifestwork-rbac.yaml | oc apply -f -
done
```

### 5.5 MCP server-side access restrictions

Beyond RBAC, the MCP server has its own access control in `config.toml`:

```toml
# Read-only mode (disables create/update/delete tools)
read_only = true

# Or allow writes but block destructive operations
disable_destructive = true

# Deny access to specific resource types
[[denied_resources]]
group = ""
version = "v1"
kind = "Secret"
```

---

## 7. Edit the System Prompt

OLS now supports consuming MCP prompts from connected servers (see Section 7.5).
The system prompt can also be customized on the OLS side for additional control.

### 7.1 Prompt architecture

The system prompt is assembled in `ols/src/prompts/prompt_generator.py` from
constants defined in `ols/customize/ols/prompts.py`:

| Constant | When used | Purpose |
|----------|-----------|---------|
| `QUERY_SYSTEM_INSTRUCTION` | Always | Main system prompt: role, expertise, behavioral rules |
| `AGENT_INSTRUCTION_GENERIC` | When `tool_call=True` and model is not Granite | Tool-calling instructions for the agent |
| `AGENT_INSTRUCTION_GRANITE` | When `tool_call=True` and model is Granite | Granite-specific tool-calling format |
| `AGENT_SYSTEM_INSTRUCTION` | When `tool_call=True` | Style guide and tool-usage rules |
| `USE_CONTEXT_INSTRUCTION` | When RAG context is provided | Instructs the LLM to use retrieved documents |
| `USE_HISTORY_INSTRUCTION` | When chat history is present | Instructs the LLM to use conversation history |

When tool calling is active, the final system prompt is:

```
QUERY_SYSTEM_INSTRUCTION + AGENT_INSTRUCTION_GENERIC + AGENT_SYSTEM_INSTRUCTION + USE_CONTEXT_INSTRUCTION + USE_HISTORY_INSTRUCTION
```

### 7.2 Current default prompts

**`QUERY_SYSTEM_INSTRUCTION`** (the main system prompt):

```
# ROLE
You are "OpenShift Lightspeed," an expert AI virtual assistant specializing in
OpenShift and related Red Hat products and services...

# INSTRUCTIONS & CONSTRAINTS
- Expertise Focus: OpenShift, ACM, ACS, Quay, Serverless, Service Mesh, Pipelines, GitOps, OpenStack
- Strict Adherence: use context/history first, then internal knowledge
- Do not hallucinate

# TASK EXECUTION
Respond to the user's query following the instructions above.
```

**`AGENT_SYSTEM_INSTRUCTION`** (appended when tools are active):

```
* Think twice before executing a tool, double-check if the tool arguments are
  really correct for your use case/need.
* Execute as many tools as possible to gather all information.
* Do not request same tool/function call with same argument.

Style guide:
* Be extremely concise.
* Remove unnecessary words.
* Prioritize key details (root cause, fix).
* Terseness must not omit critical info.
```

### 7.3 Option A: Edit the source (recommended for custom builds)

Edit `ols/customize/ols/prompts.py` directly. For example, to add ACM-specific
guidance:

```python
AGENT_SYSTEM_INSTRUCTION = """
* Think twice before executing a tool, double-check if the tool arguments are \
really correct for your use case/need.
* Execute as many tools as possible to gather all information. When you are \
satisfied with all the details then answer user query.
* Do not request same tool/function call with same argument.
* When diagnosing ACM policies, always check both the root policy (in the \
policy namespace) and the replicated policy (in the managed cluster namespace).
* For OLM issues on managed clusters, inspect Subscription, CSV, InstallPlan, \
and CatalogSource resources.

Style guide:
* Be extremely concise.
* Remove unnecessary words.
* Prioritize key details (root cause, fix).
* Terseness must not omit critical info.
"""
```

Then rebuild and push as described in Section 1.

### 7.4 Option B: External prompt file

Create a text file with your custom prompt:

```bash
cat > my-system-prompt.txt << 'EOF'
# ROLE
You are an expert Kubernetes and OpenShift assistant with access to live cluster
tools via MCP. You can list pods, inspect resources, query metrics, and manage
workloads across multiple clusters via ACM.

# INSTRUCTIONS
- Use the available tools to gather real-time information before answering.
- When multiple clusters are available, specify the target cluster.
- Be concise but include relevant resource names, namespaces, and status fields.
EOF
```

Reference it in `olsconfig.yaml`:

```yaml
ols_config:
  system_prompt_path: "my-system-prompt.txt"
```

### 7.5 MCP Prompt Support

OLS now consumes **MCP prompts** from connected servers. MCP prompts are
expert-authored diagnostic and remediation workflows that the MCP server
publishes alongside its tools. When the LLM encounters a complex issue, it
can discover and invoke an MCP prompt to receive a structured investigation
guide with live cluster data embedded.

#### How it works

1. During `generate_response()`, OLS calls `prompts/list` on every configured
   MCP server to discover available prompts.
2. Two synthetic tools are injected into the LLM's tool set:
   - **`_list_mcp_prompts`** — returns all available prompt names, descriptions,
     and required arguments.
   - **`_use_mcp_prompt`** — invokes a specific prompt on a server and returns
     the workflow messages as context.
3. The system prompt is extended with `AGENT_PROMPT_AWARENESS_INSTRUCTION` that
   tells the LLM to check for matching prompts before manual investigation.
4. The LLM decides when to invoke a prompt based on the user's query. The
   prompt handler on the server-side gathers real cluster data and returns
   structured messages (user + assistant) that guide the LLM through the
   investigation.

#### Available prompts (openshift-mcp-server)

| Prompt | Description | Arguments |
|--------|-------------|-----------|
| `plan_mustgather` | Plan a must-gather collection from an OpenShift cluster | `node_name`, `node_selector`, `source_dir`, `namespace`, `gather_command`, `timeout`, `since`, `host_network`, `keep_resources` |
| `vm-troubleshoot` | Step-by-step VirtualMachine troubleshooting guide | `namespace` (required), `name` (required) |
| `ztp-policy-diagnose` | ZTP policy diagnosis and remediation workflow | `policy_name` (required), `cluster`, `namespace` |

#### ZTP Policy Diagnosis prompt (`ztp-policy-diagnose`)

This prompt implements a multi-level investigation workflow for diagnosing
NonCompliant ACM policies in a ZTP GitOps environment:

- **Level 1 — Policy status analysis:** Identifies NonCompliant clusters and
  failing policy templates.
- **Level 2 — Root cause analysis:** Examines target resources on managed
  clusters to determine the failure category (missing resource, misconfiguration,
  missing prerequisite, version mismatch).
- **Level 3 — GitOps source analysis:** Uses git-mcp-server to clone the ZTP
  repository, navigate the PolicyGenerator structure, and locate the source CR
  definition for the failing template.
- **Level 4 — Fix strategy selection:** Evaluates the appropriate fix approach.
  YAMLs inside `source-crs/` are templates and must never be modified — if a
  change is needed, create a patch ConfigMap outside of `source-crs/` instead:
  - **No git change needed** (cluster-side fix only)
  - **ConfigMap patch overlay** (preferred for any CR modification)
  - **Profile selection** (when pre-defined profiles exist)
- **Level 5 — Confirmation:** Before committing any git change, the LLM presents
  the proposed diff to the user and asks for explicit confirmation.

**Example interaction:**

```
User: The policy ztp-policies.web-terminal-operator-status is NonCompliant on sno-abi, diagnose and fix it.

LLM: [calls _list_mcp_prompts → sees ztp-policy-diagnose]
     [calls _use_mcp_prompt(server="openshift-mcp-server",
                            prompt_name="ztp-policy-diagnose",
                            arguments='{"policy_name":"ztp-policies.web-terminal-operator-status","cluster":"sno-abi"}')]
     [receives structured investigation guide with embedded policy status]
     [follows Level 1-5 workflow using openshift-mcp-server and git-mcp-server tools]
     [presents fix to user for confirmation before committing]
```

#### Note on MCP server_instructions

The openshift-mcp-server also supports a `server_instructions` field in its TOML
config that provides hints to MCP clients about when to use its tools. This is
useful when the MCP server is used with other clients (Claude Code, Cursor, etc.):

```toml
server_instructions = """
Use this server for Kubernetes and OpenShift cluster management tasks including:
- Pods: list, get details, logs
- Resources: get, list any Kubernetes resource
- Namespaces and projects: list
- Nodes: list, view logs, get resource usage
- Helm: install, upgrade, uninstall charts
"""
```

---

## Appendix: Reference Deployment

### Deployed components

All components run in the `openshift-lightspeed` namespace:

| Deployment | Image | Purpose |
|------------|-------|---------|
| `lightspeed-app-server` | `openshift-lightspeed/lightspeed-service-api:latest` | OLS API server |
| `lightspeed-operator-controller-manager` | `openshift-lightspeed/lightspeed-operator:latest` | Operator reconciler |
| `lightspeed-console-plugin` | `registry.redhat.io/.../lightspeed-console-plugin-rhel9` | OpenShift console integration |
| `lightspeed-postgres-server` | `registry.redhat.io/rhel9/postgresql-16` | Conversation cache |
| `kubernetes-mcp-server` | `openshift-lightspeed/openshift-mcp-server:patched` | OpenShift/ACM MCP server |
| `git-mcp-server` | `openshift-lightspeed/git-mcp-server:latest` | Git repository MCP server |

### Quick reference

| What | Where |
|------|-------|
| MAX_ITERATIONS constant | `ols/constants.py` line 48 |
| Agent loop using MAX_ITERATIONS | `ols/src/query_helpers/docs_summarizer.py` |
| MCP prompt discovery & integration | `ols/src/query_helpers/docs_summarizer.py` — `generate_response()` |
| MCP prompt utility functions | `ols/utils/mcp_utils.py` — `gather_mcp_prompts()`, `get_mcp_prompt()` |
| Synthetic prompt tools | `ols/src/tools/prompt_tools.py` — `_list_mcp_prompts`, `_use_mcp_prompt` |
| Prompt awareness instruction | `ols/customize/ols/prompts.py` — `AGENT_PROMPT_AWARENESS_INSTRUCTION` |
| MCP server config schema | `OLSConfig` CR `.spec.mcpServers[]` |
| Default system prompt | `ols/customize/ols/prompts.py` |
| Prompt assembly logic | `ols/src/prompts/prompt_generator.py` |
| MCP server TOML config | ConfigMap `kubernetes-mcp-server` |
| ZTP policy diagnose prompt | `pkg/toolsets/openshift/ztp/policy_diagnose.go` (openshift-mcp-server) |
| Hub RBAC | ClusterRole `kubernetes-mcp-server-acm-managed-clusters` |
| Managed cluster RBAC | ManifestWork `kubernetes-mcp-server-rbac` in each cluster namespace |
| git-mcp-server repo | <https://github.com/edcdavid/git-mcp-server> |
| OLS operator CSV | `lightspeed-operator.v1.0.9` (contains `--service-image` arg) |

### Useful commands

```bash
# Check OLSConfig
oc get olsconfig cluster -n openshift-lightspeed -o yaml

# Check generated olsconfig.yaml
oc get cm olsconfig -n openshift-lightspeed -o jsonpath='{.data.olsconfig\.yaml}'

# Check MCP server config
oc get cm kubernetes-mcp-server -n openshift-lightspeed -o jsonpath='{.data.config\.toml}'

# Check hub RBAC
oc get clusterrole kubernetes-mcp-server-acm-managed-clusters -o yaml

# Check managed cluster ManifestWork status
oc get manifestwork kubernetes-mcp-server-rbac -n sno-abi -o jsonpath='{.status.conditions}'

# Check MAX_ITERATIONS in running pod
oc exec deployment/lightspeed-app-server -c lightspeed-service-api \
  -n openshift-lightspeed -- grep MAX_ITERATIONS /app-root/ols/constants.py

# Check operator CSV args (includes --service-image)
oc get csv lightspeed-operator.v1.0.9 -n openshift-lightspeed \
  -o jsonpath='{.spec.install.spec.deployments[0].spec.template.spec.containers[0].args}'
```
