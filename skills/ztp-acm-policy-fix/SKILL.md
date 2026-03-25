---
name: ztp-acm-policy-fix
description: >-
  Diagnose and fix ACM policy issues in ZTP (Zero Touch Provisioning) environments.
  Use when the user mentions non-compliant policies, PolicyGenTemplate, PolicyGenerator,
  TALM, CGU, ClusterGroupUpgrade, spoke cluster configuration, ZTP deploy waves,
  hub policy status, or needs to trace and fix policy source in a GitOps repo.
---

# ZTP ACM Policy Diagnosis and Fix

You MUST execute the diagnostic steps yourself using your available tools.
DO NOT output commands for the user to run. Use whatever Kubernetes, OpenShift,
or git tools you have access to (MCP servers, tool-call functions, etc.) to
retrieve the data described below, analyze it, and report your findings.

If a specific tool is not available for an operation, try equivalent tools
that can achieve the same result (e.g. a Kubernetes resource-get tool instead
of `oc get`, a git file-read tool instead of `git show`). Only as a last
resort, tell the user which specific piece of data you need and ask them to
provide it.

## Workflow

```
1. Diagnose (retrieve + analyze)  →  2. Trace to Source  →  3. Fix Source  →  3b. User Confirms  →  4. Commit + Push
```

The critical rules for fixing are in Step 3. For edge cases, read the content
of reinforcements.md (loaded alongside this skill) for deeper context.

---

## Step 1: Diagnose on the Hub

### 1a. List non-compliant policies

Retrieve all Policy resources across all namespaces. Filter to those where
`status.compliant` is not `"Compliant"`. Present a table of namespace, name,
and compliance status.

Equivalent Kubernetes API: list resources of kind `Policy`
(apiVersion `policy.open-cluster-management.io/v1`) across all namespaces,
filter by `.status.compliant != "Compliant"`.

### 1b. Inspect the non-compliant policy

For the policy the user asks about (or the first non-compliant one), retrieve
the full Policy object and extract:

- `.status.status` — per-cluster compliance breakdown
- `.spec.policy-templates[].objectDefinition` — the wrapped ConfigurationPolicy
- `.status.details` — per-template compliance messages with reasons

Classify the failure using these status reasons:
- **K8s missing** — the target CR does not exist on the spoke
- **K8s does not match** — the spoke CR exists but differs from the policy template
- **K8s creation error** — the CR could not be created (RBAC, CRD missing, invalid spec)
- **Pending** — policy has not been evaluated yet (check TALM)

### 1c. Check TALM / CGU status

If policies are managed by TALM, retrieve ClusterGroupUpgrade resources across
all namespaces. Check for:

- `spec.enable: false` — CGU is paused, nothing will happen
- `status.conditions` — look for `Progressing`, `Succeeded`, `TimedOut`
- `status.clusters` — per-cluster status within the CGU
- `status.remediationPlan` — the wave-ordered list TALM will follow

### 1d. Check ManagedCluster conditions

Retrieve the ManagedCluster resource for the failing cluster. Extract
`.status.conditions` and check:

- `ManagedClusterConditionAvailable` — is the cluster reachable?
- `ManagedClusterJoined` — has it joined the hub?
- Labels — is the `ztp-done` label present (ZTP completion signal)?

### 1e. Check ArgoCD Application sync status

Retrieve Application resources in the `openshift-gitops` namespace. If the
Application managing the policy namespace shows `OutOfSync`, `Degraded`, or
`SyncError`, the problem may be in the git source or kustomize build, not
the policy content itself.

---

## Step 2: Trace to Git Source

### 2a. Find the ArgoCD Application

From the Application resources retrieved in 1e, identify the one managing the
policy's namespace. Extract:

- `spec.source.repoURL` — the git repository
- `spec.source.path` — the directory in the repo
- `spec.source.targetRevision` — the branch/tag

### 2b. Determine PGT vs PG format

Using your git tools, read the `kustomization.yaml` at the path identified
above. Determine:

- **PGT**: `generators:` referencing files with `kind: PolicyGenTemplate`
  and `apiVersion: ran.openshift.io/v1`
- **PG**: `generators:` referencing files with `kind: PolicyGenerator`
  and `apiVersion: policy.open-cluster-management.io/v1`

### 2c. Map policy name back to source file

Policy names follow a predictable pattern:

- **PGT**: `{pgtName}-{sourceFileName}` (without `.yaml` extension)
  e.g., policy `group-du-sno-config-PerformanceProfile` comes from PGT named
  `group-du-sno-config` with `sourceFiles` entry `PerformanceProfile.yaml`

- **PG**: `{policies[].name}` directly names the policy, and each
  `manifests[].path` entry identifies the source CR

Read the source file(s) to understand what the policy is intended to enforce.

---

## Step 3: Fix the Source

### CRITICAL RULES — apply before editing

1. **NEVER edit files in `source-crs/`** — they come from the `ztp-site-generate`
   container and are overwritten on version updates. Only overlay via PGT/PG.

2. **NEVER patch Policy CRs on the hub directly** — they are generated outputs.
   Any manual edit is overwritten on the next ArgoCD sync.

3. **`fileName` must exactly match** a file path in the `source-crs/` directory
   (case-sensitive, including subdirectories).

4. **Source-CRs containing `$mcp`** require the `mcp` field to be set in the
   PGT/PG sourceFiles entry. Without it, the literal string `$mcp` is rendered.

5. **Wave ordering matters** — namespace CRs must be in an earlier wave than
   resources in that namespace. CatalogSource/Subscription must precede CRs
   managed by the operator they install.

6. **Hub-side template delimiters are `{{hub ... hub}}`**, spoke-side are
   `{{ ... }}`. Mixing them causes silent evaluation failures.

7. **`complianceType` defaults to `musthave`** — extra fields on the spoke are
   ignored. Use `mustonlyhave` for exact-match only when intentional.

8. **`remediationAction` at Policy level overrides ConfigurationPolicy level** —
   per-CR remediation settings in sourceFiles are ignored if the Policy-level
   setting is different.

9. **Do not add `metadata.namespace` to cluster-scoped resources** (MachineConfig,
   ClusterRole, CatalogSource, etc.) in sourceFiles overlays.

10. **Overlay fields merge, they do not replace.** To remove a field from a
    source-cr, use `$patch: delete`. Omitting a field does not remove it.

If the issue is not explained by the rules above, read the reinforcements
reference for deeper context on that specific category (e.g., wave ordering,
binding rules, disconnected environments).

### Common fix patterns

**Missing CR on spoke (K8s missing):**
- Verify the `fileName` is correct and exists in `source-crs/`
- Check wave ordering — the namespace or operator dependency may not be ready
- Check binding rules / placement labels — the cluster may not be targeted

**Spoke CR does not match policy (K8s does not match):**
- Compare the policy template fields with the spoke CR
- If the spoke CR has controller-managed fields, switch to `musthave` instead of
  `mustonlyhave`
- Check if another policy manages the same CR (overlapping ownership)

**CR creation error:**
- Check if the CRD exists on the spoke (operator may not be installed yet — wave issue)
- Validate the CR spec against the CRD schema
- Check RBAC — the policy controller needs permissions to create the resource

**Policy stuck in Pending:**
- Check TALM CGU is enabled (`spec.enable: true`)
- Check earlier waves are compliant (TALM processes sequentially)
- Check for inform-only policies blocking the CGU (they never auto-remediate)

### PGT source structure (ran.openshift.io/v1)

```yaml
apiVersion: ran.openshift.io/v1
kind: PolicyGenTemplate
metadata:
  name: group-du-sno-config
spec:
  bindingRules:
    group-du-sno: ""
  mcp: worker
  sourceFiles:
    - fileName: PerformanceProfile.yaml
      policyName: "config"
      spec:
        cpu:
          isolated: "2-31"
          reserved: "0-1"
```

### PG source structure (policy.open-cluster-management.io/v1)

```yaml
apiVersion: policy.open-cluster-management.io/v1
kind: PolicyGenerator
metadata:
  name: group-du-sno
policyDefaults:
  namespace: ztp-group
  placement:
    labelSelector:
      group-du-sno: ""
  remediationAction: enforce
policies:
  - name: group-du-sno-config
    manifests:
      - path: source-crs/PerformanceProfile.yaml
        patches:
          - spec:
              cpu:
                isolated: "2-31"
                reserved: "0-1"
```

Key schema differences:
- PGT uses `sourceFiles[].fileName` / PG uses `policies[].manifests[].path`
- PGT uses `bindingRules` / PG uses `policyDefaults.placement.labelSelector`
- PGT uses `sourceFiles[].policyName` / PG uses `policies[].name`
- PGT uses top-level `mcp` / PG patches `$mcp` via the `patches` field

---

## Step 3b: Confirm with the User Before Applying

**You MUST NOT commit or push until the user explicitly approves.**

After determining the fix in Step 3, present all proposed changes as a
unified patch. To produce the patch:

1. Write the proposed changes to the files using your git tools.
2. Use a git-diff tool (e.g. unstaged diff) to generate the unified diff
   covering all modified and new files together.
3. Present the full patch output to the user.

If a git-diff tool is unavailable, construct the patch manually in unified
diff format (`---`/`+++`, `@@` hunks, `+`/`-` lines).

In 1-3 sentences, explain what the patch does and why it fixes the diagnosed
issue. Reference the specific status reason from Step 1 (e.g., "This adds
the missing CatalogSource that the Subscription depends on, resolving the
'K8s missing' status").

Ask the user to confirm with clear phrasing such as: "Shall I commit and
push this change?" Do NOT proceed to Step 4 until the user explicitly
approves. If the user requests modifications, revise the changes, regenerate
the patch, and present it again.

---

## Step 4: Validate, Commit, Push

### 4a. Validate locally (if possible)

If you can run kustomize: `kustomize build --enable-alpha-plugins <path>`
and inspect the rendered Policy YAML to confirm correctness.

### 4b. Commit and push

Using your git tools, stage the modified files, commit with a descriptive
message following this pattern: `fix(<policy-name>): <brief description>`,
and push to the branch matching the ArgoCD Application's `targetRevision`.

### 4c. Verify sync

After pushing, re-check the ArgoCD Application status and then re-check
policy compliance on the hub to confirm the fix took effect.

---

## Diagnosis Decision Tree

```
Policy non-compliant
├── Status: "K8s missing"
│   ├── Check fileName exists in source-crs/
│   ├── Check wave ordering (namespace/operator before dependents)
│   ├── Check binding rules (cluster labels match?)
│   └── Check TALM CGU enabled and not stalled
├── Status: "K8s does not match"
│   ├── Compare policy template vs spoke CR
│   ├── Check complianceType (musthave vs mustonlyhave)
│   └── Check for conflicting policies on same CR
├── Status: "K8s creation error"
│   ├── CRD exists on spoke? (operator installed?)
│   ├── Valid CR spec? (schema mismatch?)
│   └── RBAC sufficient?
├── Status: "Pending" / no status
│   ├── TALM CGU enabled?
│   ├── Earlier waves compliant?
│   └── Any inform-only policies blocking?
└── ArgoCD "OutOfSync" / "SyncError"
    ├── kustomize build error in git source?
    ├── Invalid YAML syntax?
    └── Missing source-crs file reference?
```
