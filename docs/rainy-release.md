# Rainy WebUI releases

The current upstream baseline is Open WebUI v0.14.3,
`dd63cdd5ee1124ca10ac73bdea8fae7744dc5be5`. Keep local features as separate
commits on top of upstream so future versions can be merged in Git.

## Upstream synchronization

Fetch from the read-only `upstream` remote and merge the selected upstream tag
or commit into `dev` with `--no-ff`. Use `Merge upstream Open WebUI <tag-or-sha>`
as the merge message. Preserve the original upstream commits, including their
author identities and signatures. Resolve conflicts in the merge commit and
test the resulting tree before release.

### Codex long chats at the next upstream merge

[PR #37023](https://github.com/open-webui/open-webui/pull/37023) implements
the fix for [#37013](https://github.com/open-webui/open-webui/issues/37013).
On the first merge that includes the fix, keep upstream's resume and fork
logic in `utils/agents/codex.py` and remove the `resume_thread` import,
`plugins/codex_resume.py`, and this reminder. Preserve local visualization
support. Update `test/rainy/test_codex_completion.py` for upstream's metadata
limit (1 in the PR, 3 locally) and error message. Keep the checks that both
requests set `excludeTurns` and that a fork mismatch prevents `turn/start`.

## Development and release branches

| Branch | Role |
| --- | --- |
| `dev` | Codex completes local testing here. Rainy can build a candidate wheel on demand and test it in an isolated WebUI instance. |
| `main` | Administrator-controlled release source. Its merge commit is the formal release version. |

### Local release

The authoritative `main` lives in a local repository owned by `rainy-admin`,
with its Git metadata and release files in an administrator-controlled path.
`rainy` owns a separate development repository and cannot update that
authoritative ref. Use this same ownership arrangement for the gateway.

Give the administrator one pasteable command for the verified release
package. The command verifies the package before running it from
administrator-owned staging. The following steps describe what happens
inside the release process.

1. Codex commits the changes on `dev` and tests the exact candidate. The
   handoff records the candidate SHA, tested Git tree and test results. Include
   a Git bundle whenever the admin repository needs the candidate commit.
2. The script verifies the handoff, imports the recorded candidate with native
   Git and runs `git merge --no-ff "$candidate_sha"` on the administrator's
   `main`. It checks that the merge tree matches the tested tree. A changed
   tree goes back through candidate validation.
3. The script builds the formal wheel from the merge SHA or verifies the
   already-built CI artifact for that exact SHA. For a local build use the
   existing Node, npm and Python toolchain with
   `APP_BUILD_CHANNEL=main APP_BUILD_HASH="$release_sha" python -m build --wheel`.
   Use the merge SHA as the release version and record it with the artifact
   SHA-256. Pin any additional inputs as well. Gateway packages, for
   example, need the approved Usage assets and their commit or checksum.
4. The script checks the production prerequisites, applies the verified
   artifact, runs the health checks and rolls back if activation fails.
   Reuse the project's existing verification and rollback path. The test
   evidence comes from Codex or CI so the administrator can run the command
   once. Keep the previous artifact and necessary configuration for rollback.

Use a fresh temporary directory for each build or apply and remove it,
including incomplete output, on exit. Use `/tmp` for small jobs and a
disk-backed temporary directory such as `/var/tmp` if the build would fill a
memory-backed `/tmp`. Stage atomic replacements on the destination filesystem.
Reuse the existing verified artifacts, toolchain and dependency caches. Keep
Go, uv and npm caches outside the disposable build directory.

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

Publish tested commits to `dev` as needed. To build a candidate wheel, run
`github-sync open-webui build-dev FULL_DEV_SHA` using the managed GitHub
transport. It checks that the full SHA is in the published `dev` history and
points `ci/dev` to it using the existing deploy key. GitHub Actions builds that
exact commit when it contains this workflow. Python CI also runs when relevant
backend paths change. Requesting the current `ci/dev` SHA again leaves the
branch in place. Use **Re-run jobs** in GitHub Actions to retry that run.

A synchronized two-parent `main` commit triggers a formal build at that
exact SHA. Each artifact contains the wheel, its `GIT_COMMIT` and `GIT_TREE`,
automated `TESTS.txt` and a `SHA256SUMS` covering those files. Verify the
artifact against the local release SHA before using it.

Keep Zotero data, private test inputs and runtime configuration outside the
checkout. On a managed development host, use the GitHub transport documented
in the local `AGENTS.md` to fetch or publish the exact tested `dev` commit.
The deployment account runs the outgoing history check. Review changed
templates and fixtures for embedded content. Build publicly from committed
source and synthetic fixtures.

The gateway follows the same order. Build its formal bundle using its own
`deploy/admin/build-bundle.sh` at the administrator's `main` merge SHA, record
the SHA and checksum, then apply the bundle through the gateway release process.

## Candidate smoke checks

Codex or CI completes the checks relevant to a change before handing it off.

| Area | Check on the isolated candidate |
| --- | --- |
| Composer | Select a Codex model on desktop and mobile. Change reasoning and Fast, reload, and verify the selected values are sent on the next turn. Check context and status display. |
| Chat attachments | Upload via picker, paste and drop. Preview the attachment, save a copy to the Singapore-dated inbox, and verify the temporary original expires after 24 hours. |
| Native sessions | Complete a normal turn and a turn with subagents. Disconnect then reconnect and confirm progress and final text continue. |
| Zotero | Enable the site Function and toolbar, browse the live library, insert citations and selected passages, and open a PDF. Provision the private query data as described in the Zotero adapter README. Verify missing-PDF WebDAV recovery separately where the Zotero desktop extension is installed. |
| Workbench | Use the existing SSO gateway/module-loading deployment and Open Terminal release. Verify browser login and session recovery, static frontend loading, and preview filenames. Test these with the new wheel before promotion. |

Site configuration, Zotero data and the existing authentication services are
provisioned separately. OSS/direct transfers and their retention are managed
in the gateway repository. Keep separate source commits for these components.
