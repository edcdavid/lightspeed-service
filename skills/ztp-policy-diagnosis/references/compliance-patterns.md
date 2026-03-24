# Compliance Message Patterns

## Message-to-Root-Cause Mapping

| Message pattern | Meaning |
|---|---|
| `Compliant; notification - ... found as specified` | Resource matches desired state |
| `NonCompliant; violation - ... not found` | Resource does not exist |
| `NonCompliant; violation - ... has ... but expected ...` | Field value mismatch |
| `NonCompliant; violation - field is immutable` | Cannot update after creation |
| `Compliant` then `NonCompliant` alternating | Oscillation (operator reverts enforced state) |
| Empty objectDefinition values | Hub template `fromConfigMap` failed |

## Wave Ordering (ztp-deploy-wave)

ZTP applies resources in wave order via the annotation
`ran.openshift.io/ztp-deploy-wave`. Lower waves deploy first.

| Wave | Typical resources |
|---|---|
| 1 | Namespaces, ServiceAccounts |
| 2 | OperatorGroups, CatalogSources |
| 10 | Subscriptions |
| 100 | Operator CRs (post-install configuration) |

A resource in wave 2 depending on a namespace created in wave 10 is a wave
ordering violation — the namespace does not exist yet when the resource is
applied.

## Kubernetes Resources Accessed

| Resource | API Group/Version/Resource |
|---|---|
| Policy | `policy.open-cluster-management.io/v1/policies` |
| PlacementBinding | `policy.open-cluster-management.io/v1/placementbindings` |
| PlacementDecision | `cluster.open-cluster-management.io/v1beta1/placementdecisions` |
| ArgoCD Application | `argoproj.io/v1alpha1/applications` |
