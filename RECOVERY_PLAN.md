# UniFetch self-healing downloads

## Target

A completed library file can be checked against its original SHA-256. If damaged, UniFetch can reconstruct it locally when protection covers the damage, or fetch only the missing byte ranges from an authorized copy. A user can see exactly how much file data came from each source. This applies to the host library, including the separate Wi-Fi library. A separate browser Save copy stays outside UniFetch.

## Execution order and acceptance criteria

1. **Record the original bytes.** Build a versioned local index of SHA-256 block hashes and original size for new results after conversion and source verification. Bind it to the job's existing output digest. Add an option for standard or extra offline protection. Check older files against their existing SHA-256 before building an index. A damaged file must never become a fresh baseline.
2. **Reconstruct locally.** Use interleaved XOR parity with one recovery block per group of up to 16 or 8 data blocks. Spread consecutive blocks across groups. A healthy parity block can restore one missing block in its group. Validate the index, parity and every recovered block. Handle short final blocks, truncation and extra bytes. A scan must work with networking unavailable.
3. **Repair remaining blocks online.** If local repair cannot finish, report the required bytes. Only on an explicit request, take a fresh direct URL to the identical output. Reuse existing public URL checks, redirects, range validation, bounded parallel workers and retries. Reject unsupported ranges or wrong bytes. Never automatically fall back to a whole download. Keep completed links out of persistent metadata.
4. **Publish safely.** Run work off HTTP threads with one operation per job. Stage repairs separately, verify the full SHA-256 and replace atomically only on success. Reject conflicting actions, changed files and unsafe paths. Remove temporary files on failure or restart. Keep existing files intact when protection cannot be created. Show damage distinctly and prevent saving known damaged results.
5. **Expose controls.** Offer protection during download and import, plus a recovery panel for completed files. Show storage cost, last result, progress, repair breakdown, limits and actionable errors. Allow changing protection only against an intact file.
6. **Prove recovery.** Run loopback tests using disposable files for multiple corrupt blocks, same-group damage, mixed recovery, offline operation, changed sources, metadata corruption, restart, legacy files and converted outputs. Assert the original hash, requested ranges, and that failed repairs never change the damaged copy. Run the existing regression tests and inspect desktop and narrow layouts. Rebuild and verify the portable ZIP without including library data.

## Limits

Protection is optional and uses extra host storage. A temporary full output copy needs free disk space during repair. A lost library, missing recovery records plus a damaged original, or excessive damage without an identical source may be unrecoverable. Keep separate backups of important files. A local digest detects changes since the original download. Authenticity requires a trusted publisher checksum.
