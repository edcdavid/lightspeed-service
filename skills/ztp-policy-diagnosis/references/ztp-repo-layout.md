# ZTP Repository Layout

Typical directory structure for a ZTP GitOps repository managed by ArgoCD:

```
site-policies/
├── kustomization.yaml
├── policies-namespace.yaml
├── managedclusterbinding.yaml
├── fleet/                      # fleet-wide policies
│   ├── kustomization.yaml
│   └── source-crs/            # READ-ONLY upstream templates
└── <site>/
    ├── kustomization.yaml
    └── PolicyGenerator YAML    # the file you edit

site-configs/
├── kustomization.yaml
├── resources/
│   └── active-ocp-version.yaml
└── <hub>/
    ├── kustomization.yaml
    └── cluster SiteConfig YAMLs
```

## source-crs/ Constraint

`source-crs/` directories contain shared upstream CR templates. **Never
modify files inside them.** Edits are overwritten on ZTP upgrade and may
break other policies. All customization must happen through PolicyGenerator
patches, ConfigMap overlays, or new files created outside `source-crs/`.

## PolicyGenerator YAML Structure

```yaml
apiVersion: policy.open-cluster-management.io/v1
kind: PolicyGenerator
metadata:
  name: fleet-policies
placementBindingDefaults:
  name: fleet-placement-binding
policyDefaults:
  namespace: ztp-policies
  remediationAction: inform
  evaluationInterval:
    compliant: never
    noncompliant: 10s
  placement:
    labelSelector:
      matchExpressions:
        - key: common
          operator: In
          values: ["true"]
policies:
  - name: web-terminal-operator
    manifests:
      - path: source-crs/WebTerminalSubscription.yaml
        patches:
          - spec:
              channel: fast
              source: redhat-operators
    remediationAction: enforce
```

## ACM Policy Lifecycle

```
PolicyGenerator YAML
  → kustomize build → Policy + PlacementBinding + Placement CRs
  → ArgoCD syncs to hub cluster
  → ACM replicates policy to managed cluster namespaces
  → Config policy controller evaluates compliance
  → If enforce: controller applies objectDefinition to managed cluster
  → Status propagated back to hub policy
```
