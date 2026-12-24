# Owner Decision — A-2 Sync Trust Boundary

**Status:** Accepted by Owner; binding implementation clarification for v0.4.5 Mission A-2.
**Date:** 2026-12-22
**Architecture:** Approved Hybrid Candidate Lifecycle unchanged.
**Protocol:** 3, unchanged.

## Decision

The strict isolation requirements in the Contract Errata apply to Patch Candidate, Mission Candidate, and all non-Sync Bridge operations within their approved scope.

The existing Sync operation retains its approved behavior, including network Fetch capability and its SSH/signature trust model, as required by Engineering Mission §5. This is a narrowly scoped Sync exception, not a general exemption from Git Runtime isolation.

## Mandatory implementation boundaries

1. Fetch and other Sync operations must use explicit, command-specific Runtime Profiles when migrated.
2. Existing SSH and signature trust behavior must be preserved only through explicitly identified and controlled trust inputs.
3. The complete parent Environment and Global Git Configuration must never be passed through indiscriminately.
4. Credential Helper, interactive prompting, and other credential-acquisition mechanisms remain a separate unresolved trust-policy item. Fetch permission does not authorize them by implication.
5. Push remains prohibited.
6. All approved Patch/Mission isolation differences remain binding.
7. SSH, credential, and signature-verification preservation may be claimed only after actual Owner-environment evidence.

## A-2 execution consequence

A-2 may proceed on work independent of unresolved Sync trust inputs. Fetch and Merge migration remain blocked until the applicable trust mechanisms are identified and compatibility is demonstrated.

This decision does not change the approved architecture or Protocol 3 and does not authorize automatic publication, PR creation, merging, or release.

## Evidence boundary

This decision resolves the policy scope conflict between the strict-isolation provisions and the existing Sync behavior. It does not identify the actual Owner SSH configuration, SSH agent, host-key/identity sources, credential mechanisms, Global/System trust values, or signing-verification material. Those remain evidence gaps until observed in the actual Owner environment.
