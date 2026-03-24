# Fix Strategies

## Strategy A — No Git Change Needed

Cluster-side operations only:
- Restart a failing pod or operator
- Approve a pending InstallPlan
- Fix ManagedCluster labels so Placement selects the cluster
- Approve pending CSRs

Use when the policy definition is correct but the cluster state needs
a one-time fix.

## Strategy B — Edit the PolicyGenerator YAML

The most common fix. Modify the PolicyGenerator YAML to change:
- `patches` — channel, version, field values
- `remediationAction` — switch between enforce/inform
- `evaluationInterval` — adjust compliant/noncompliant intervals
- `placement.labelSelector` — fix which clusters are targeted
- `manifests` — add or remove manifest entries
- `ztp-deploy-wave` annotations — fix ordering dependencies

## Strategy C — Create Files Outside source-crs/

When new resources are needed that don't exist in upstream templates:
- New CRs (Namespace, ConfigMap, custom resources)
- New PolicyGenerator files for additional policies
- Namespace YAML for prerequisites

Any file outside `source-crs/` is fully editable.

## Strategy D — Fix ConfigMap Data Resources

For hub template issues where `fromConfigMap` resolves to empty:
- Add missing keys to the referenced ConfigMap
- Correct values in existing ConfigMap entries
- Verify the ConfigMap exists in the expected namespace

## Strategy E — ConfigMap Patch Overlay

Only needed when an upstream `source-crs/` template has incorrect defaults
that cannot be overridden via the PolicyGenerator `patches` field. Create
a ConfigMap that the hub template references via `fromConfigMap` to
inject the correct values at policy evaluation time.

## Decision Flow

1. Is the policy definition correct? → **Strategy A**
2. Can the fix be done via PolicyGenerator patches? → **Strategy B**
3. Need a new resource? → **Strategy C**
4. Hub template referencing missing data? → **Strategy D**
5. Upstream template defaults wrong, patches insufficient? → **Strategy E**
