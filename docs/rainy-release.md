# Rainy WebUI releases

The upstream starting point is Open WebUI v0.13.5,
`926f826eaef6179c092a936eede6c7363e425975`. Keep local features as separate
commits on top of upstream so future versions can be merged in Git.

## Nightly and release branches

| Branch | Role |
| --- | --- |
| `dev` | Codex completes local testing here. Rainy tests the nightly wheel in an isolated WebUI instance. |
| `main` | Administrator-controlled release source. Its merge commit is the formal release version. |

### Local release

The authoritative `main` lives in a local repository owned by `rainy-admin`,
with its Git metadata and release files in an administrator-controlled path.
`rainy` owns a separate development repository and cannot update that
authoritative ref. Use this same ownership arrangement for the gateway.

1. On `dev`, record the exact candidate SHA after local tests and nightly
   smoke tests. Use a Git bundle and checksum to hand the tested commit to
   the administrator. The administrator reads the local handoff through SSH
   or the console and verifies the checksum and bundle with native Git.
2. In the administrator's checkout, fetch the bundle into a development
   handoff ref, verify it contains the approved SHA, then run
   `git merge --no-ff "$candidate_sha"` on `main`. If the merge changes the
   tested source tree, review and test the difference before proceeding.
3. Build the formal wheel from the exact `main` merge SHA. With Node 22,
   npm and Python's `build` installed, build with
   `APP_BUILD_CHANNEL=main APP_BUILD_HASH="$release_sha" python -m build --wheel`.
   Verify the wheel checksum, deploy through the administrator's existing
   release process and run the health checks. Retain the previous artifact
   and service configuration for rollback.

The administrator can obtain a candidate bundle with native Git from the
handoff path. For a bundle made with
`git bundle create candidate.bundle refs/heads/dev ^BASE_SHA`, the admin
repository must already contain `BASE_SHA`. After checking the checksum, use
`git bundle verify /path/candidate.bundle` and
`git fetch /path/candidate.bundle refs/heads/dev:refs/rainy/handoff`.
Compare the fetched ref with the candidate SHA recorded at testing time.
If the handoff is in Rainy's private workspace, the administrator can copy it
from their SSH session with `sudo -u rainy -- cat /absolute/path/candidate.bundle
> candidate.bundle` in an administrator-owned staging directory. Copy the
checksum the same way, then verify and import the files as the administrator.

### Optional GitHub builds

GitHub synchronization is a separate operation. Once deliberately synced and
enabled, the workflow builds `dev` at 01:15 Singapore time and accepts a manual
nightly run. A push to `dev` also builds that exact pushed commit. A synchronized
two-parent `main` commit triggers a formal build at that exact SHA. Each
artifact contains a wheel, `GIT_COMMIT` and `SHA256SUMS`.
The workflow file must be present on the default branch to run on a schedule.
An administrator can download the artifact in a browser or through GitHub CLI
using their own credentials, and verify it against the local release SHA.

Keep Zotero data, private test inputs and runtime configuration outside the
checkout. Before synchronizing, run `python3 scripts/rainy-check-public.py main dev`
and review changed templates and fixtures for embedded content. Enable the
same Git history check on native pushes with
`git config --local core.hooksPath .githooks`. Build publicly from committed
source and synthetic fixtures.

The gateway follows the same order. Build its formal bundle using its own
`deploy/admin/build-bundle.sh` at the administrator's `main` merge SHA, record
the SHA and checksum, then apply the bundle through the gateway release process.

## Baseline smoke checks

| Area | Check on the isolated candidate |
| --- | --- |
| Composer | Select a Codex model on desktop and mobile. Change reasoning and Fast, reload, and verify the selected values are sent on the next turn. Check context and status display. |
| Chat attachments | Upload via picker, paste and drop. Open the preview, save to the selected project, and verify expired attachments stop opening. Keep the site’s 24-hour attachment cleanup service in the deployment. |
| Native sessions | Complete a normal turn and a turn with subagents. Disconnect then reconnect and confirm progress and final text continue. |
| Zotero | Enable the site Function and toolbar, browse the live library, insert citations and selected passages, and open a PDF. Provision the private query data as described in the Zotero adapter README. Verify missing-PDF WebDAV recovery separately where the Zotero desktop extension is installed. |
| Workbench | Use the existing SSO gateway/module-loading deployment and Open Terminal release. Verify browser login and session recovery, static frontend loading, and preview filenames. Test these with the new wheel before promotion. |

Site configuration, Zotero data and the existing authentication services are
provisioned separately. OSS/direct transfers and their retention are managed
in the gateway repository. Keep separate source commits for these components.
