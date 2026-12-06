# Evaluation replay inputs

- **MEME v1** includes 1,673 response fixtures and 2,726 local
  `nomic-embed-text:v1.5` vectors at digest `0a109f422b47`. These cover the
  transcript and oracle publications and the 144-item judge audit. The gzip
  bundles are JSON maps keyed by canonical SHA-256 request or embedding keys.
  Embedding rows contain dimensions and vectors. The responses and embeddings
  are derived from MEME's nofiller data at revision
  `7d02962893e7274cd76405b537516ecb824dfc9f`, licensed CC BY 4.0.
  [MEME dataset](https://huggingface.co/datasets/meme-benchmark/MEME) ·
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ·
  [MEME paper](https://arxiv.org/abs/2605.12477)
- **ForgetEval v1** contains synthetic mutation-target responses for both
  policies and the usage records for their recording. It uses English cases
  from Lethe at `b6053b7bdacc78a91b9ea4bb25f32edad278c495` (MIT).
  [Pinned Lethe source](https://github.com/deeplethe/lethe/tree/b6053b7bdacc78a91b9ea4bb25f32edad278c495)
- Own-suite records preserve the separate DEV and frozen held-out namespaces.
  [Own-suite replay rules](../METRICS.md#artifacts-and-commands)
