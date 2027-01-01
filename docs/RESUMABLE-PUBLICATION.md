# Resumable public publication

`scripts/publication.py` is a separate, stdlib companion to `release.py`. It does
not build, sign, notarize, launch, install, or rerun accepted verification.
Its only target is `jdotc1/dicom-anonymizer`; repository metadata must say public.
Use authenticated `gh` as `jdotc1`, after explicit authorization for this release.

Only a finalized assembly can be selected. The existing state must record
completed signing, strict signature, stapling, ticket validation, Gatekeeper and
download creation, plus Accepted notarization. Assembly, public profile, release
selection, tag, build and immutable target must agree. Only its `download.zip`
is uploaded, under a deterministic public filename.

Example for a future authorized release (not an instruction to publish now):

```sh
python3 scripts/publication.py --output /path/to/finalized-assembly \
  --title 'DICOM Anonymizer Preview N' --notes-file /path/to/release-notes.md \
  --authorize-publish
```

The local `publication.json` binds the original selection, archive filesystem
identity, release text and the label of the download. A lock prevents concurrent local
publication. Each mutation is journaled before invocation. Resume with exactly
the same arguments: release/tag, asset and publication state are read back before
any mutation. Existing unrelated releases/assets are never overwritten or
deleted. A matching size alone cannot adopt an asset: the release must be
the draft that this journal created, and name, state and label must match too. A draft tag may not exist until GitHub publishes it; any
existing tag must resolve to the selected commit, including annotated tags.
Publication checks the final tag again.

If a lost response actually completed, readback adopts that result without
repeating the mutation. If the outcome is absent, stop and inspect GitHub first.
`--retry-absent` explicitly permits retry only after a new absence readback.
An operation previously recorded completed but now missing always stops. Network
or permission failures are never evidence of absence. Do not remove journals or
locks to bypass an unresolved outcome. Preserve local state outside the archive.

## Evidence limits

No archive is rehashed. Device/inode/size/mtime/ctime detect ordinary local
replacement; they do not establish cryptographic equality or adversarial race
protection. Remote name, size, state and label establish upload reconciliation,
not byte-for-byte integrity or independent package verification. Accepted
packaging receipts supply that earlier evidence. Remote concurrent changes can
still require manual reconciliation; GitHub publication has no transaction
spanning all API calls. The tool does not remove unrelated assets.

The new mocked tests cover completion/resume, lost create/upload/publish
responses, uncertain absence requiring explicit retry, archive replacement,
unfinalized packages, missing authority, conflicting assets, wrong tags,
unowned drafts and remote failures. No GitHub call or real archive was used.

## Upload transport

The upload uses an absolute, fixed `https://uploads.github.com/repos/...` API
endpoint with `--hostname github.com` and the selected archive as `--input`.
This avoids Enterprise-style REST prefixes for an uploads-host relative URL.
GitHub CLI's auth transport normalizes `*.github.com` to `github.com` before
looking up credentials; it does not require separate uploads-host credentials.
Source references: [absolute URL handling](https://github.com/cli/cli/blob/trunk/pkg/cmd/api/http.go),
[auth transport](https://github.com/cli/cli/blob/trunk/api/http_client.go), and
[hostname normalization](https://github.com/cli/go-gh/blob/trunk/pkg/auth/auth.go).
No credentials were printed or copied. Both initial and post-upload asset lists
are paginated, including when the selected asset is beyond the first 100.

## Automatic delayed-visibility reconciliation — delivered in Preview 23

After Preview 22, visibility reconciliation repeats **reads only**. Each phase
uses at most four observations, separated by 1-, 2- and 4-second waits. It covers
the created release, selected uploaded asset, final published state/tag and
published-journal resume while a tag or draft view is stale. The existing local
lock remains held throughout, preserving one local publisher per journal.

An operation is still journaled before its mutation. A missing result never
causes an automatic create/upload/publish retry. A resumed publish that still
looks like a draft is observed before the mutation guard considers an explicit
retry. `--retry-absent` retains its inspection prerequisite; completed operations
that remain missing are refused even with that flag. The archive selection,
text, target, asset label and original journal remain unchanged.

Conflicting release metadata, asset ownership/size/state, duplicate selected
assets, changed tags and changed archive identity stop progression. Post-upload
confirmation now rejects duplicate/conflicting selected assets explicitly.
Final publication observations validate the full expected release metadata.
Authentication, permission and network/read errors propagate immediately; they
are not treated as absence or silently retried.

If visibility never arrives, the error names the phase and instructs the owner
to rerun the identical command with the same `--output`, `--title`,
`--notes-file` and `--authorize-publish`. The journal is preserved. Do not delete
it or use an absent-operation override without inspecting remote state.

The bound applies to observation count and intentional waits, not total
wall-clock duration: individual `gh` requests retain their existing execution
behavior. Mock checks do not establish live GitHub timing. No new CLI flags,
app interfaces or engine policies are introduced.

### Focused evidence

Seventeen new mocked methods passed as composite evidence: thirteen initial
cases, two new lost-response/stale-draft resume cases, and two new published-tag
resume/final-metadata cases. Only the affected publication-timeout resume case
was repeated after the resumed-publication source change. All other passing
unchanged cases and accepted publication/packaging/app receipts were reused.
Read-only review found no blockers; its identified branch-coverage gaps were
covered by the two new tag/metadata cases.

## Sanitation prerequisite

The shared sanitation gate checks the selected source, release text and archive
before journal creation or API access. Signing, notarization and finalization
also enforce their app/archive boundaries. Unchanged accepted sanitation inputs
reuse private receipts. See `PUBLICATION-SAFETY.md` for setup, refusal behavior,
cache identities and the limits of local hooks. Existing publication journals and
mutation reconciliation remain unchanged.
