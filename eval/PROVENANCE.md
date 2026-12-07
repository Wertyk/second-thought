# Evaluation source provenance

Published results preserve the Git commit IDs captured in the original
repository. The public subtree split changes commit IDs while preserving the
tree ID of the `second-thought/` directory. Each row maps a recorded revision
to that directory tree, computed with `git rev-parse <recorded-sha>:second-thought`.

| Recorded commit | Second Thought tree |
| --- | --- |
| `28fe0119da000920a8da2cc570108e05390f532b` | `42635e83b43ebaebe49311658faeaf558a8c6d8a` |
| `4695607c4ce133a08491f506bdf5e6d387864489` | `d7f36233ea17d147085a84f6292de4dd7850e11f` |
| `576e0f35ead036c8bdce3a5708d84250c976260f` | `183818916a25c46a2410470618b1312012adb103` |
| `5e5685be6da2743fbb6604cbed3b571e2c7fcff1` | `7ac30f67e52374d515a0f4c29b6e2de846f49862` |
| `5e921e47c96b4dc6399158f157be61158bc35aeb` | `c3de2dfd26f230da53588142612592e3e693de1d` |
| `6af2a90e0cad27a9f0a3460e20f2518255102041` | `42a7074437f664c56bb10fff136466e55ded2fe4` |
| `bb0dce30eab56b31a7555dc848b7c7bd47762037` | `438f1f2a55ffb40e6f7996c55ad389fc6c0bef6e` |
| `cea41f96bbe5770f0c7dc7c3680f8fa10d619c7b` | `8b8599da1ffdbb9b2bde94c4ddfcc0f02f479bd4` |
| `e24f4e0418f1b26bbd4b3f9810807916153052b7` | `50f63fd33a54b0f5a96f41e92c256e443e60ccdc` |
| `f8f7b41de538398daf8055d5b784b5b31de0ddc8` | `d7f36233ea17d147085a84f6292de4dd7850e11f` |

In the public clone, look up the tree as field two in the commit history.

```sh
git log --format='%H %T' | awk -v tree=SECOND_THOUGHT_TREE '$2 == tree { print $1 }'
```

Replace `SECOND_THOUGHT_TREE` with the ID from the table. Any matching commit
has the recorded revision's committed project files. Use the archive's
`dirty` flag and `source_tree_sha256`, when present, for the run's
working-tree provenance. Older artifacts with a null `git_sha` have no
recorded revision to look up.
