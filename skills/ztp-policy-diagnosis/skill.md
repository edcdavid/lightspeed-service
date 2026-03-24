---
name: ztp-policy-diagnosis
description: Diagnose NonCompliant ACM policies in ZTP GitOps environments. Use when debugging ZTP policies, investigating NonCompliant status, troubleshooting PolicyGenerator failures, or when the user mentions ACM policy compliance, zero touch provisioning issues, or cluster policy remediation.
---

# ZTP Policy Diagnosis and Remediation

Structured workflow for diagnosing and fixing NonCompliant ACM policies in a
ZTP (Zero Touch Provisioning) GitOps environment managed by ArgoCD and
PolicyGenerator.

## 1. Gather Context

Determine from the user:
- **Policy name** (full or partial, e.g. `ztp-policies.web-terminal-operator-status`)
- **Cluster name** (e.g. `sno-abi`; omit for all clusters)
- **Namespace** (default: `ztp-policies`)

## 2. Invoke the MCP Prompt

Call `ztp-policy-diagnose` via the kubernetes-mcp-server with the gathered arguments. This pre-fetches policy status, compliance history, placement bindings, placement decisions, and ArgoCD application state from the hub cluster.

If the MCP prompt is unavailable, fetch the data manually using kubectl/oc:

- `oc get policy -A` filtered by policy name
- `oc get policy <namespace>.<policy_name> -n <cluster> -o yaml` for replicated policy details
- `oc get placementbinding -n <namespace> -o yaml` for placement bindings
- `oc get placementdecision -n <namespace> -l cluster.open-cluster-management.io/placement=<name>` for selected clusters
- `oc get application -A` filtered by keywords (policy, ztp, site, fleet, gitops) for ArgoCD state

## 3. Pattern-Match Before Deep Investigation

Check the pre-fetched data for these indicators — if one matches, skip directly to the corresponding root cause:

| Indicator | Root cause |
|---|---|
| No clusters in compliance data | Placement label mismatch — policy not bound to any cluster |
| Rapid Compliant/NonCompliant alternation in history | Oscillating compliance — enforce mode fights a cluster operator |
| "field is immutable" or "Invalid value" in message | Immutable field enforcement failure |
| Empty values in objectDefinition | Hub template rendering failure (missing ConfigMap key for fromConfigMap) |
| "not found" in compliance message | Missing namespace or prerequisite resource |
| Short evaluationInterval + enforce + repeated updates | Oscillation pattern |
| Resource depends on namespace from higher deploy-wave | Wave ordering violation (ztp-deploy-wave dependency inversion) |

## 4. Root Cause Analysis

For each NonCompliant template, examine the target resource on the managed cluster using kubernetes-mcp-server tools with the `cluster` parameter. Classify into one of these categories:

- **Missing resource** — does not exist on managed cluster
- **Misconfiguration** — exists but has wrong field values
- **Missing prerequisite** — dependency (Namespace, CatalogSource, OperatorGroup, Subscription) absent
- **Version/channel mismatch** — spec references unavailable operator version/channel
- **Oscillating compliance** — enforce mode fights a cluster operator that reverts the change
- **Placement not matching** — Placement selects zero clusters
- **Immutable field rejection** — API rejects enforce on a field that cannot be updated after creation
- **Hub template failure** — `fromConfigMap` resolved to empty (referenced key missing)
- **Wave ordering violation** — resource depends on a higher `ztp-deploy-wave` not yet applied
- **Status condition mismatch** — validator expects a condition the resource never satisfies

## 5. GitOps Source Inspection

Locate the ZTP git repository from the ArgoCD Application's `repoURL`. If git-mcp-server is available, call `git_session_start` **once** and reuse the returned `repo_path` for all subsequent operations.

Refer to `references/ztp-repo-layout.md` for the typical repository structure and the `source-crs/` read-only constraint.

Find the PolicyGenerator YAML that produces the failing policy and examine its manifest paths, patches, placement, and `remediationAction`.

## 6. Fix Strategy

Select the least-invasive approach. Refer to `references/fix-strategies.md` for the full decision matrix.

| Strategy | When to use |
|---|---|
| **A — No git change** | Cluster-side fix: restart pod, approve InstallPlan, fix labels |
| **B — Edit PolicyGenerator YAML** | Most common. Change patches, channel, version, remediationAction, evaluationInterval, placement labelSelector, wave annotations |
| **C — Create files outside source-crs/** | New CRs, ConfigMaps, Namespace YAMLs, or PolicyGenerator files |
| **D — Fix ConfigMap data** | Hub template issues — add/correct keys in referenced ConfigMap |
| **E — ConfigMap patch overlay** | Override upstream source-crs defaults that cannot be fixed via PolicyGenerator patches |

## 7. Implement and Confirm

1. Verify no changed files are inside `source-crs/`
2. Present the proposed fix (files, diff, strategy) to the user
3. Wait for explicit user confirmation before committing
4. Commit and push using git-mcp-server (or instruct user to do so manually)
5. Monitor ArgoCD sync status and policy compliance after the change

## 8. Report

Summarize findings:

```
- Policy: <name>
- Affected clusters: <list>
- Root cause: <category> — <description>
- Fix strategy: <A/B/C/D/E> — <rationale>
- Changes made: <file paths and description>
- Result: Compliant / Pending sync / Requires manual intervention
```

## Quality Standards

- Always cite the specific compliance message, event, or log line that reveals the cause.
- Never modify files inside `source-crs/` — these are read-only upstream templates.
- Call `git_session_start` only once per session; reuse the returned repo path.
- Check `ztp-deploy-wave` annotations when resources depend on other resources.
- If a policy oscillates under `enforce`, switch to `inform` and fix the underlying conflict.
- Do not suggest destructive cluster-side actions without explicit warning.
- If evidence is insufficient, ask one focused clarification question rather than speculating.
