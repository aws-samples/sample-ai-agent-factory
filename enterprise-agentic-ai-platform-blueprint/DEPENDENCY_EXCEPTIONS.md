# Dependency exceptions

`npm audit --package-lock-only` is expected to report **one high-severity finding and
twenty-three moderate-severity ones** in this package, all of them recorded below, and
nothing critical. If you see anything beyond these entries, it is new and it is yours
to fix.

```
24 vulnerabilities (23 moderate, 1 high)
```

Last checked on 2026-12-12, against the advisories published by that day. `npm audit`
counts every package that has an advisory or depends on one that has, so the twenty-four
are eight advisories in three packages: `brace-expansion` (SEC-032), and `glob` and
`minimatch` (the entry after it).

Each exception records what was accepted, why it cannot be fixed here, what the
real exposure is, and the condition that retires the exception. Review on every
`aws-cdk-lib` bump, on every `jest` bump and on every `eslint` bump.

---

## SEC-032 — `brace-expansion` 5.0.9 bundled inside `aws-cdk-lib`

| | |
|---|---|
| **Status** | Accepted. A release of `aws-cdk-lib` that bundles a fixed copy now exists; adopting it is a change of its own (see below) |
| **Advisories** | [GHSA-qhr7-859c-m2p7](https://github.com/advisories/GHSA-qhr7-859c-m2p7) / CVE-2026-102278 (high, fixed 5.0.11)<br>[GHSA-6j4f-fj2g-mc7p](https://github.com/advisories/GHSA-6j4f-fj2g-mc7p) / CVE-2026-102276 (high, fixed 5.0.10)<br>[GHSA-q2hr-2g5m-vwhr](https://github.com/advisories/GHSA-q2hr-2g5m-vwhr) / CVE-2026-102277 (medium, fixed 5.0.12) |
| **Installed** | `brace-expansion` 5.0.9, at `node_modules/aws-cdk-lib/node_modules/brace-expansion` |
| **Accepted on** | 2026-10-06, against `aws-cdk-lib` 2.272.0. Checked again on 2026-12-04 |

### Why it cannot be fixed here

The vulnerable copy ships **inside the `aws-cdk-lib` tarball** as a bundled
dependency. Its lockfile entry carries `"inBundle": true` and no `resolved` URL:

```json
"node_modules/aws-cdk-lib/node_modules/brace-expansion": {
  "version": "5.0.9",
  "inBundle": true,
  ...
}
```

npm `overrides` do not apply to bundled dependencies. This was tested, not assumed:
a scoped `{"aws-cdk-lib": {"brace-expansion": "^5.0.12"}}` override was added, npm
re-installed, and the nested copy stayed at 5.0.9. The override was removed rather
than left in place as dead configuration.

When this was accepted, `aws-cdk-lib` 2.272.0 was the latest published release and
there was no version to upgrade to. That has changed: `aws-cdk-lib` 2.278.0 bundles
`brace-expansion` 5.0.13 (read from the published tarball on 2026-12-04). The lock file
still holds 2.272.0, because moving the library is not a lock-file change in this
package:

- `pipelines/artifact-cleanup-provider.ts` gives the Workload pipeline's S3 auto-delete
  provider a patched copy of the 2.272.0 handler
  (`pipelines/assets/s3-auto-delete-objects-handler/`), and first compares the handler
  of the installed library with a recorded SHA-256. With 2.278.0 installed, synthesis
  of the Workload pipeline stops with `Artifact cleanup: unexpected provider bundle;
  review the compatibility patch before upgrading CDK.` (measured on 2026-12-04). The
  patch has to be reviewed against the new handler, and made again or retired, before
  anything else can be said about the new library.
- The `aws-cdk` CLI has to move with the library (see the retirement condition).
- Every template is produced by the library, so the result is released through the
  pipelines like any other change. The Workload pipeline's templates under 2.278.0
  could not be compared with the present ones: synthesis does not get that far.

`npm audit fix` would make that move by itself, because 2.278.0 is inside the declared
`^2.150.0`. Do not run it in this package without the review above.

Do **not** attempt to work around it with a `postinstall` patch. That would make
the lockfile describe a tree that is not what gets installed, which is a worse
property for a reference implementation than a documented accepted finding.

### Actual exposure

All three advisories are denial of service through brace-pattern expansion: two by
uncontrolled recursion causing stack exhaustion, one by quadratic-time expansion
burning CPU. None is a code-execution or information-disclosure issue.

Inside `aws-cdk-lib`, `brace-expansion` is reached through the glob matching used for
asset discovery during synthesis. That means:

- it executes at **`cdk synth` time, on a developer machine or in the build pipeline**,
  never in deployed infrastructure;
- the input is the **project's own glob patterns**, authored by whoever is running the
  synth, so triggering it requires supplying a hostile pattern to your own build;
- no trust or privilege boundary is crossed, and no deployed workload is reachable
  through it.

The worst realistic outcome is a build that hangs or crashes. That is tolerable for a
build-time toolchain dependency until the library is moved.

### Retirement condition

Clear this exception when the package moves to an `aws-cdk-lib` release that bundles
`brace-expansion` 5.0.12 or later. Release 2.278.0 does, so the condition that is left
is the move itself: review the artifact cleanup patch first (above), then check:

```bash
npm view aws-cdk-lib version
npm install aws-cdk-lib@latest
npm ls brace-expansion --all | grep -A1 aws-cdk-lib
npm audit --package-lock-only
```

Remember that an `aws-cdk-lib` bump also requires the `aws-cdk` CLI to move with it:
the library emits a cloud assembly schema the pinned CLI must be able to read, or
every `cdk synth` fails with `You need at least CLI version ... to read this manifest`.

---

## `glob` and `minimatch` in the test and lint tooling and in the `aws-cdk-lib` bundle

| | |
|---|---|
| **Status** | Accepted, no fix inside the declared version ranges |
| **Advisories** | [GHSA-3g3m-2fjr-6pw4](https://github.com/advisories/GHSA-3g3m-2fjr-6pw4) (moderate, `glob` 9.0.0 and later, before 13.0.7: a cancelled walk goes on reading the file system)<br>[GHSA-qxr8-q827-836c](https://github.com/advisories/GHSA-qxr8-q827-836c) (moderate, `glob` 13.0.5 to 14.0.5: `ignore` patterns are expanded without the limit that applies to the pattern)<br>[GHSA-c6wh-w8c3-cv3g](https://github.com/advisories/GHSA-c6wh-w8c3-cv3g) (moderate, every `glob` up to 14.0.5, published on 2026-12-04: an absolute `ignore` pattern is not applied when the path of `root` or `cwd` holds braces)<br>[GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249) (moderate, `minimatch` 7.0.0 and later, before 11.0.1: denial of service through amplified pattern parts)<br>[GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4) (moderate, `minimatch` 7.4.0 to 11.0.7: the output of `minimatch.escape()` can match more or less than the literal) |
| **Installed** | `glob` 13.0.6 under `@jest/reporters`, `jest-config` and `jest-runtime` (jest 30.5.2)<br>`glob` 10.5.0 and `minimatch` 9.0.9 under `test-exclude` 7.0.2 (coverage instrumentation, reached through `ts-jest`)<br>`glob` 7.2.3 at the top level, under `rimraf` 3.0.2: the cache of `eslint` 8.57.1 (`file-entry-cache` 6.0.1, `flat-cache` 3.2.0)<br>`minimatch` 10.2.6 at the top level, used by jest's `glob` and by `test-exclude`<br>`minimatch` 10.2.5 bundled inside `aws-cdk-lib` 2.272.0 |
| **Accepted on** | 2026-12-04; the third `glob` advisory and the copy under `eslint` on 2026-12-12 |

### Why it cannot be fixed here

- jest 30.5.2 is the latest release, and its packages require `glob ^13.0.6`. Every
  `glob` 13 release is inside the range of the third advisory, and the releases outside
  all three ranges, 14.0.6 and later, are outside `^13`.
- `test-exclude` 7.0.2 requires `glob ^10.4.1` and `minimatch ^10.2.2`, and jest's `glob`
  requires `minimatch ^10.2.2`. The fixed `minimatch` releases are 11.0.8 and later.
- For these, `npm audit fix` offers only `--force`, which would install jest 30.4.2:
  a release below the declared `^30.5.2`.
- `eslint` 8.57.1 is the last release of ESLint 8. Its `file-entry-cache ^6.0.1` requires
  `flat-cache ^3.0.4`, that one `rimraf ^3.0.2`, and that one `glob ^7.1.3`. ESLint 9 and
  ESLint 10 install neither `rimraf` nor `glob` (9.39.5 and 10.17.0, lock-only installs on
  2026-12-12). For this copy `npm audit fix` offers only `--force` too, which would install
  eslint 10.17.0: two majors above the declared `^8.57.0`.
- An `overrides` entry could push a newer major of `glob` and of `minimatch` under jest.
  It was not added: the test runner would then run on majors that no jest release
  declares.
- The copy inside `aws-cdk-lib` is bundled, as in SEC-032, and leaves with the same
  move: 2.278.0 bundles `minimatch` 11.0.9.

### Actual exposure

All of it is build-time. jest, its coverage instrumentation, the linter and the CDK
library's asset discovery run on a developer machine or in the build pipeline, over this
project's own patterns and its own file tree. Two of the advisories are denial of service
through a pattern, one lets a cancelled directory walk go on, one leaves an absolute
`ignore` pattern unapplied when the path of the working directory holds braces, and one
is a wrong match by `minimatch.escape()`. Whoever can supply the pattern can already
change the build. No deployed resource runs this code.

The `glob` 7.2.3 under `rimraf` is loaded and not called: `flat-cache` 3.2.0 deletes its
cache file with `rimraf(file, { glob: false })`, and `rimraf` 3.0.2 switches globbing off
for that value.

### Retirement condition

Clear the entries under jest when a jest release requires a `glob` later than 14.0.5 and
a `minimatch` 11.0.8 or later, and the one in the bundle together with SEC-032. The copy
under `eslint` leaves with a move to ESLint 9 or later, which is a change of its own.
To check:

```bash
npm view jest version
npm update jest ts-jest
npm ls glob minimatch --all
npm audit --package-lock-only
```

---

## Resolved, kept for the record

### `cross-spawn` — fixed 2026-12-04, no longer a finding

[GHSA-ghv9-86vm-4v8m](https://github.com/advisories/GHSA-ghv9-86vm-4v8m) (critical) and
[GHSA-m6qr-m48x-3xhh](https://github.com/advisories/GHSA-m6qr-m48x-3xhh) (high): command
injection on Windows when a batch file is spawned, and argument injection on Windows
through backslashes before a double quote, in `cross-spawn` 7.0.0 and later, before
7.1.0. Both were published after this record was last reviewed.
`cross-spawn` arrives through the lint and test tooling (`eslint`, jest's `execa`, and
the `glob` under `test-exclude`). The lock file moved from 7.0.6 to 7.1.2, inside the
ranges those packages declare; `package.json` did not change.

Verified on a clean checkout with `npm ci`, `npx tsc --noEmit`, `npm run lint` and
`npm test` (85 suites, 2,031 tests passed, 2 skipped).

### `minimatch` under `@typescript-eslint` — fixed 2026-12-04, no longer a finding

Five of the moderate findings came from the `minimatch` that
`@typescript-eslint/typescript-estree` 8.71.1 used. The lint tooling moved from 8.71.1
to 8.74.0, inside the declared range, and its parser now brings its own `minimatch`
11.0.10. `npm run lint` gave the same result with both.

### `sprintf-js` — fixed 2026-10-06, no longer an exception

Twenty moderate findings previously fanned out from a single root: `sprintf-js`, whose
advisory range is `*` with no patched release in existence. It arrived through jest's
coverage tooling:

```
jest -> babel-jest -> babel-plugin-istanbul -> @istanbuljs/load-nyc-config
     -> js-yaml@3.x -> argparse@1.x -> sprintf-js
```

It was removed from the tree entirely by pinning `argparse` forward:

```json
"overrides": { "argparse": "^2.0.1" }
```

`argparse` 2.x dropped the `sprintf-js` dependency, so the whole chain disappears.
This is safe because `js-yaml` 3.x requires `argparse` **only in its CLI binary**
(`bin/js-yaml.js`); the library code never imports it, and nothing in this repository
invokes that binary. `@istanbuljs/load-nyc-config` does not use `argparse` directly
at all, and only parses YAML when an `.nycrc.yml` or `.nycrc.yaml` file exists, which
this package does not have.

Verified after the override with `npm run build`, `npm run lint`, `npm test`
(63 suites, 759 tests), `npx jest --coverage` to exercise the coverage path that
pulls `load-nyc-config` in, and `npm run synth`. All passed.
