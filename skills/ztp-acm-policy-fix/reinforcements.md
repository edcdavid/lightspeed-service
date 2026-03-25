# ZTP / ACM Policy — Non-Obvious Rules Reference

This is the exhaustive list of rules that are poorly documented or easy to get
wrong. Apply these rules when diagnosing or fixing ZTP policies. When a rule
references checking or retrieving a resource, use your available tools to
perform the operation — do not output commands for the user to run.

---

## Source-CRs and Overlay Mechanics

1. **Never edit files in `source-crs/`.** They are extracted from the
   `ztp-site-generate` container image and are overwritten on version updates.
   Always overlay via PGT/PG.

2. **`fileName` must exactly match** the path inside `source-crs/`, including
   subdirectories and case (e.g., `PtpConfigSlave.yaml`). A mismatch silently
   produces no output or a confusing kustomize error.

3. **Source-CRs containing `$mcp`** require the `mcp` field in the PGT/PG
   sourceFiles entry. If omitted, the literal string `$mcp` ends up in the
   rendered policy and fails silently on the spoke.

4. **Overlay fields are strategically merged**, not replaced. Adding a key under
   `spec:` does not remove other keys in the source-cr. To remove a field, use
   `$patch: delete`.

5. **Some source-crs contain `$patch` directives or special annotations.** User
   overlays can interact with these unpredictably. Always render locally
   (`kustomize build`) and inspect output before committing.

6. **`complianceType` defaults to `musthave`** — the spoke object only needs to
   contain the specified fields. Extra fields do not cause non-compliance. Use
   `mustonlyhave` for exact-match, but beware: it strips fields added by
   controllers/operators.

## Policy Naming and Size Constraints

7. **Rendered policy names follow `{pgtName}-{sourceFileName}`** (without
   `.yaml`). Combined with the ACM namespace prefix, this can exceed the
   Kubernetes 253-character name limit. Keep PGT names short.

8. **Policies wrapping large CRs can exceed the etcd object size limit**
   (~1.5 MB). Split large configurations across multiple policies or
   sourceFiles entries.

9. **Each sourceFiles entry in a single `policies` block becomes one
   ConfigurationPolicy inside one parent Policy.** Grouping too many source-crs
   in one policy means a single non-compliant CR makes the entire policy
   non-compliant, obscuring the root cause.

## Wave Ordering

10. **Waves are processed sequentially by TALM.** All policies in wave N must be
    compliant before wave N+1 begins. Waves cannot be skipped.

11. **Namespaces must be in an earlier wave** than resources that live in them.
    Same-wave namespace + resource creation is a race condition.

12. **Operator installation order across waves:** CatalogSource -> Subscription
    -> OperatorGroup must precede any CR the operator's controller manages. The
    operator must be running before its CRDs exist on the spoke.

13. **PerformanceProfile and Tuned CRs trigger node reboots** via MachineConfig.
    Place them in late waves to avoid premature reboots.

14. **ZTP deploy waves (`ran.openshift.io/ztp-deploy-wave`) are not ArgoCD sync
    waves.** They are independent mechanisms. ZTP waves control TALM rollout
    order; ArgoCD sync waves control git-to-hub sync order.

## Hub-Side vs. Spoke-Side

15. **Policy, PlacementBinding, PlacementRule/Placement are hub-side objects.**
    The CRs inside `object-templates` are spoke-side. Never put hub-side fields
    (like `remediationAction`) inside source-cr overlays.

16. **Hub-side template delimiters are `{{hub ... hub}}`**, spoke-side are
    `{{ ... }}`. Hub templates are evaluated at policy creation time; spoke
    templates at enforcement time. Mixing them causes silent failures.

17. **`fromConfigMap` / `fromSecret` are hub-side functions** that pull values
    from the hub cluster. **`lookup` is spoke-side.** Using `lookup` in hub
    delimiters silently returns empty.

18. **Do not add `metadata.namespace` to cluster-scoped resources** (ClusterRole,
    MachineConfig, CatalogSource, etc.) in source-cr overlays. ACM rejects the
    policy or produces unexpected placement behavior.

## Binding Rules and Cluster Targeting

19. **`bindingRules` (PGT) / `placement.labelSelector` (PG) generate the
    PlacementRule/Placement.** Changing a label selector changes which clusters
    receive the policy. This is the most common cause of "policy exists but
    cluster is not targeted."

20. **The common/group/site hierarchy is convention, not enforced by tooling.**
    Mislabeling a ManagedCluster (missing `common: "true"`, wrong
    `group-du-sno`, etc.) silently excludes it from policies. No error is raised.

21. **A cluster can match multiple PGTs.** If two PGTs generate policies managing
    the same CR (same GVK + name + namespace), the policies conflict. TALM
    flip-flops between them. Ensure no overlapping CR ownership.

## TALM / ClusterGroupUpgrade

22. **TALM determines apply order by wave annotation**, not by the order policies
    are listed in the CGU `spec.managedPolicies`. Listing order is irrelevant.

23. **Inform-only policies block CGU progression.** TALM waits for all policies
    in a wave to be compliant. An inform-only policy never auto-remediates, so
    the CGU stalls forever.

24. **`maxConcurrency`** controls how many clusters update in parallel, not policy
    order. Setting it too high on large fleets overwhelms the hub API.

25. **TALM precaching must complete before the upgrade wave starts.** If
    precaching is not enabled or fails, the upgrade wave times out. Configured
    via `spec.preCaching`, not in the policy.

26. **`spec.enable: false` on a CGU** means it will not start. Forgetting to set
    it to `true` is a common "nothing happens" issue.

27. **CGU timeout (`spec.remediationStrategy.timeout`)** is per-cluster, in
    minutes. If a cluster cannot become compliant within this window, TALM marks
    it failed and moves on.

## ZTP Completion and Lifecycle

28. **The `ztp-done` validator policy** checks specific CRs on the spoke. If
    modified or its source-cr is altered, the `ztp-done` label is never applied
    and the cluster appears perpetually "in progress."

29. **The label `ztp-done: ""` on ManagedCluster** is the completion signal.
    Manually setting or removing it bypasses validation — only do this when
    debugging.

30. **After ZTP completes, policies remain enforced.** Drift on the spoke is
    continuously corrected. To make a spoke-side change persistent, update the
    policy source in Git.

## PGT vs. PG Schema Differences

31. **PGT (`ran.openshift.io/v1`) and PG
    (`policy.open-cluster-management.io/v1`) have different schemas.** Key
    differences:
    - `sourceFiles` (PGT) vs `policies[].manifests` (PG)
    - `bindingRules` (PGT) vs `policyDefaults.placement.labelSelector` (PG)
    - `sourceFiles[].policyName` (PGT) vs `policies[].name` (PG)
    - Top-level `mcp` (PGT) vs patches-based `$mcp` substitution (PG)

    Do not copy-paste between formats without schema translation.

32. **PGT is a kustomize generator plugin; PG uses the Policy Generator binary.**
    The `kustomization.yaml` `generators:` configuration differs. Wrong config
    produces silent no-output.

33. **`policyDefaults` in PG are overridden by per-policy settings.** Per-policy
    `remediationAction`, `severity`, `complianceType` take precedence over
    defaults.

## ArgoCD / GitOps Integration

34. **`spec.syncPolicy.automated.prune: true`** means removing a PGT from Git
    deletes generated policies from the hub. If prune is false, orphaned policies
    remain and enforce stale config on spokes.

35. **ArgoCD health checks for Policy objects may not be built-in.** Custom
    resource health checks in the ArgoCD ConfigMap
    (`resource.customizations.health`) may be needed, or policies appear
    "Progressing" forever in the ArgoCD UI.

36. **The ArgoCD Application must point to the correct `path` and `repoURL`.**
    A common error is the kustomization.yaml at a different directory depth.
    ArgoCD shows "path does not exist" but the error can be vague.

37. **Git directory structure is conventional:** `siteconfig/` for SiteConfig
    CRs, `policygentemplates/` for PGTs/PGs, each with their own
    `kustomization.yaml`. Mixing SiteConfig and PGT in the same kustomization
    causes generator conflicts.

## Disconnected / Air-Gapped Environments

38. **ICSP / IDMS / ITMS must be in place before operator Subscriptions.** Without
    image mirroring config, operator pods cannot pull images and the Subscription
    stays at InstallPlan pending.

39. **CatalogSource must reference the local registry mirror** in disconnected
    environments. The default source-cr has the upstream image — it must be
    overlaid.

40. **TLS trust for the local registry** (additional trust bundle ConfigMap
    referenced by `image.config.openshift.io/cluster`) must be applied before
    any CatalogSource or image pull targeting the local registry.

## SiteConfig vs. PGT/PG Boundary

41. **SiteConfig generates day-0/day-1 installation manifests** (BareMetalHost,
    NMStateConfig, InstallConfigOverrides, etc.). **PGT/PG generates day-2
    configuration policies.** Never put day-2 config in SiteConfig or day-0
    resources in PGT.

42. **ClusterImageSet must exist on the hub before SiteConfig references it.** A
    missing ClusterImageSet causes AgentClusterInstall to stall with no obvious
    error.

43. **BMH credential Secrets** referenced by SiteConfig must be in the cluster's
    namespace on the hub. They are not auto-generated.

## Miscellaneous Gotchas

44. **`remediationAction` at the Policy level overrides the ConfigurationPolicy
    level.** If PGT/PG sets `enforce` at the Policy level, per-CR settings are
    ignored.

45. **`evaluationInterval`** controls how often the policy controller re-evaluates
    compliance. For stable policies, set `compliant: "never"` or a long interval
    to reduce hub API load.

46. **Subscription `installPlanApproval: Automatic` vs `Manual`** affects operator
    upgrades. `Automatic` means auto-upgrade when a new version appears. For
    controlled environments, use `Manual` with TALM-managed approvals.

47. **OperatorGroup `spec.targetNamespaces`** may default to the operator's
    namespace. Some operators (SRIOV, PTP) require `AllNamespaces` install mode.
    Wrong OperatorGroup = operator installs but never reconciles cluster-wide CRs.

48. **The `ztp-site-generate` container version must match the RHACM/ZTP version
    on the hub.** Mixing versions (e.g., 4.12 source-crs with 4.14 ACM) causes
    subtle schema mismatches that surface as spoke-side reconciliation failures.

49. **MachineConfig rendered by PerformanceProfile or Tuned triggers a
    MachineConfigPool render cycle.** Multiple such CRs in the same wave cause
    multiple node reboots. Batch them in the same wave to coalesce reboots.

50. **Disabling the policy addon in `KlusterletAddonConfig`**
    (`spec.policyController.enabled: false`) means policies are never evaluated
    on that spoke — a silent, devastating misconfiguration.
