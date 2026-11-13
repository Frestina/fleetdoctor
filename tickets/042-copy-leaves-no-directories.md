---
id: "042"
title: A copy that does not go ahead leaves the home as it was
milestone: M8 Loose ends
depends_on: ["039"]
---

# 042 A copy that does not go ahead leaves the home as it was

## Goal

A `file.copy` that refuses after it started leaves nothing behind, not even
an empty directory.

Found in 039. Where `~/.config/app` is missing, `checks/file/fix-copy.sh`
makes it with `mkdir -p` before it writes the temp file and checks its
hash. A refusal after that (the bytes do not hash to the source's, or a
file appeared at the path meanwhile) leaves the new, empty directories
behind. Nothing the user had is lost, but the home changed with no fix
done, which rule 2 does not allow: the user approved a copy, not a
directory without one. 039's tests make the parent first, so they test the
guard alone and do not see it.

## Spec

- [Carrying out a fix](../SPEC.md#carrying-out-a-fix): `file.copy` to a
  machine without the file, its directories made only once the bytes are
  known good, and removed when the copy does not go ahead
- [What must never happen](../SPEC.md#what-must-never-happen), rule 2

## Scope

- `fix-copy.sh`: decode and hash the bytes before any `mkdir`, into memory
  or a temp file that needs no new directory (the temp file goes beside the
  path, so check the hash of what was decoded before making the parents).
- Note which parents `mkdir` makes (the first missing one down), and when
  the copy then does not go ahead (the link fails because something is
  there, a later check refuses), remove the temp file and then those
  directories, deepest first, each only while it is still empty
  (`rmdir`), so nothing that appeared there meanwhile goes.
- The copy over an existing file is unchanged: it makes no directories.

## Done when

- [x] A test like 039's hash test, without making the parent first: the
      copy is refused, and a snapshot of the home (modes included) equals
      the one before the fix.
- [x] A test where a file appears at the path right before the link (039's
      chmod wrapper): refused; the file that appeared, and the directories
      holding it, stay, the temp file is gone, and nothing else changed.
      (The directories it made go when nothing appeared in them: a refusal
      after `mkdir` with them still empty leaves the home as it was.)
- [x] A test where something else is put into a directory the fix made,
      before the fix gives up: that directory and what was put there stay.
- [x] A copy that goes ahead still makes the missing parents, as before.
