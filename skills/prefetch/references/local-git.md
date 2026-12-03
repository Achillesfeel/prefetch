# Commit metadata from local Git

For immutable commit metadata, use the requested checkout when it contains the commits. Check object types first. A single `git show` over all the IDs causes four problems:
- It drops repeated IDs.
- One missing ID fails the whole command (exit 128, no output at all).
- A tree, blob or tag ID prints its raw content.
- Under a PTY it opens a pager and hangs.

Do not pass `--no-lazy-fetch`: git before 2.44 rejects it. Set `GIT_NO_LAZY_FETCH=1` in the environment instead. Git 2.44 and later then fetch nothing from a promisor remote. On older git in a partial clone, a missing object can still be fetched, so check first with `git config --get-regexp 'remote\..*\.promisor'`.

1. Run `git cat-file --batch-check` over every input ID. It prints one line per input, in input order and with duplicates kept: `<id> <type> <size>`, or `<id> missing`.
2. Run one `git --no-pager show` over the unique IDs whose type is `commit`, and map each `%H` to its subject.
3. Rebuild the result in input order, with duplicates. On a local-only task, report each `missing` ID or non-commit type as a gap. When GitHub lookup is in scope, use it for those items and label each item's source. Keep the repository intact: resolving metadata needs no checkout switch or fetch.

```bash
export GIT_NO_LAZY_FETCH=1
repo="<checkout>"
ids=(<full-id-1> <full-id-2> <full-id-1>)
mapfile -t info < <(printf '%s\n' "${ids[@]}" | git --no-replace-objects -C "$repo" cat-file --batch-check)
[ "${#info[@]}" -eq "${#ids[@]}" ] || { echo 'git cat-file failed' >&2; exit 1; }
mapfile -t commits < <(for l in "${info[@]}"; do read -r i t _ <<<"$l"; [ "$t" = commit ] && echo "$i"; done | sort -u)
declare -A subj
if [ "${#commits[@]}" -gt 0 ]; then
  while IFS=$'\t' read -r h s; do subj[$h]=$s; done < <(git --no-pager --no-replace-objects -C "$repo" show --no-patch --no-notes --no-show-signature --no-walk=unsorted --format='%H%x09%s' "${commits[@]}")
fi
for l in "${info[@]}"; do
  read -r i t _ <<<"$l"
  if [ "$t" = commit ]; then printf '%s\t%s\n' "$i" "${subj[$i]}"; else printf '%s\t[%s]\n' "$i" "$t"; fi
done
```

```powershell
$env:GIT_NO_LAZY_FETCH = '1'
$repo = '<checkout>'
$ids = @('<full-id-1>', '<full-id-2>', '<full-id-1>')
$info = @($ids | git --no-replace-objects -C $repo cat-file --batch-check)
if ($LASTEXITCODE -or $info.Count -ne $ids.Count) { throw 'git cat-file failed' }
$commits = @(for ($i = 0; $i -lt $ids.Count; $i++) { if ($info[$i].Split(' ')[1] -eq 'commit') { $ids[$i] } }) | Select-Object -Unique
$subj = @{}
if ($commits) {
    git --no-pager --no-replace-objects -C $repo show --no-patch --no-notes --no-show-signature --no-walk=unsorted --format='%H%x09%s' $commits |
        ForEach-Object { $h, $s = $_ -split "`t", 2; $subj[$h] = $s }
    if ($LASTEXITCODE) { throw 'git show failed' }
}
for ($i = 0; $i -lt $ids.Count; $i++) {
    $t = $info[$i].Split(' ')[1]
    if ($t -eq 'commit') { "$($ids[$i])`t$($subj[$ids[$i]])" } else { "$($ids[$i])`t[$t]" }
}
```
