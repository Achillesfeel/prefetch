---
name: prefetch
description: Prefetch many independent GitHub reads at once. Use whenever a task needs three or more read-only GitHub REST calls (commits, PRs, issues, files, releases, API pages) or the subjects of a list of commit SHAs. It runs gh api GET requests in parallel with retries, paging, a size cap and a deadline, or reads commit metadata from local Git without fetching. Fetch first, then work on the results. Not for step-by-step debugging where each read depends on the last, one or two reads, writes, GraphQL, or local files.
---

# Prefetch

Fetch everything a task will read before working on it, so later steps (or many cheap agents, see [bare-agents](https://github.com/Achillesfeel/bare-agents)) spend their effort on the work rather than on fetching. Keep work in its authorised repository and permission context. For local files, send independent reads together in the host's normal tool call instead; this skill is for GitHub and commit metadata.

## When not to use

Skip this skill for step-by-step debugging, where each read depends on the last, and for one or two reads. Also skip it for writes and for GraphQL. Make those calls directly.

## Commit metadata from local Git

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

## GitHub reads

An explicit GitHub read-back, a REST API check or a question about current GitHub state needs a live request to the named repository, even when identical commits are available locally. Check the response against the requested IDs. On failure, report which remote check failed: a local copy cannot establish what GitHub returned.

For independent GitHub REST reads:
- **Login.** First run `gh auth status`. If gh is missing or not logged in, stop and tell the user. Do not install gh or ask for a token.
- **The helper.** Use [the helper](scripts/prefetch.py) from this installed skill.
- **Endpoints.** Pass each relative endpoint as its own argument, or put one per line in a UTF-8 or UTF-16 file and pass it with `--list-file`.
  - Use `--list-file` for long batches: a huge argument list can pass the Windows command-line limit of about 32,767 characters.
  - Always write the full `owner/repo`. Never use the `{owner}` or `{repo}` placeholders: gh fills them from the current folder's git remote, which can silently target the wrong repository.
- **Scope.** Use only endpoints the task already calls for. Keep the existing CLI account, repository and network permissions.

For commit subjects, or the first line of a text field, use the built-in `--first-line` with a plain field selector.

A `--jq` given on the command line applies to every endpoint. For a mixed batch, give each endpoint its own filter in the `--list-file`: put the endpoint, a tab, then the filter (for example `repos/OWNER/REPO/pulls/7<TAB>.state`). Lines without a filter use the command-line `--jq`, if any. A filter that produces nothing is still ok, but the row gets a `note` saying the filter may not fit that reply, so check it. `--first-line` needs a filter for every endpoint, and it is refused with `--paginate`, because it would keep only the first line of all the pages together. `--paginate` and `--max-bytes` always apply to the whole batch.

Quoting jq filters:
- Prefer filters that need no double quotes, such as `.commit.message`.
- When a filter needs a string literal, put the whole expression in single quotes.
- On Windows PowerShell 5.1 and PowerShell 7.0–7.2, native argument passing strips embedded double quotes. Escape each one as `\"` inside the single-quoted string.
- On PowerShell 7.3 and later, the default `PSNativeCommandArgumentPassing` passes them unchanged, so add no backslash.
- In bash, single quotes keep double quotes as they are.

To pass a list of endpoints, use `@paths` in PowerShell and `"${paths[@]}"` in bash.

```bash
python3 -I -B "<installed skill>/scripts/prefetch.py" --jq .commit.message --first-line "repos/OWNER/REPO/commits/REF1" "repos/OWNER/REPO/commits/REF2"
```

```powershell
python -I -B "<installed skill>/scripts/prefetch.py" --jq .commit.message --first-line "repos/OWNER/REPO/commits/REF1" "repos/OWNER/REPO/commits/REF2"
```

How it runs:
- **Concurrency.** It runs eight GET requests at once by default. `--jobs` takes 1 to 16. Use `--jobs 1` for a sequential comparison, or a lower width when the service asks for less traffic.
- **Rate limits.** A rate-limited request is retried up to three times, waiting at most 60 seconds in all, and honouring a stated Retry-After.
- **Query strings** belong in the endpoint.
- **Pagination.** List endpoints return a single page, 30 items by default. Add `per_page`/`page` query parameters, or `--paginate` to fetch every page. With `--jq`, the filter runs per page, as in gh. Without it, array pages are merged into one list.

What comes back:
- `--jq` returns text. Without it, each successful result keeps the JSON type that GitHub returned.
- **Size cap.** A response over `--max-bytes` (default 1,000,000; 0 for no cap) becomes a failed row with its size in `bytes`.
- **Failed rows.** An HTML page (for example from a proxy) and output that is not JSON become failed rows. Bytes that are not valid UTF-8 are replaced, and the row gets a `warning`.
- **Deadline.** The whole batch stops at `--deadline` (default 300 seconds), and unfinished requests become exit 124 rows.
- **Order.** Results arrive in input order. With `--jsonl`, each row is printed as one JSON line as soon as it finishes, with an `index` giving its input position, so a caller that times out still keeps the finished rows.
- **Exit status.** A nonzero exit means at least one request, or the input, failed. Check each result before depending on it.

These are outside this reader: an empty batch, a write, a CLI option passed as a path, and a full URL.
