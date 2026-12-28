# Model assets

The JSON manifest pairs each filename with its byte count and SHA-256. Installers verify immutable revisions in `/var/lib/localai/models/`. These weights are never part of a source archive, image build context or dashboard.

| Asset | Purpose | Publisher |
| --- | --- | --- |
| Qwen3.5 2B Q4_K_M and F16 projector | Default text and vision pair in `alternative.json` | [Model](https://huggingface.co/Qwen/Qwen3.5-2B) and [GGUF](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/tree/f6d5376be1edb4d416d56da11e5397a961aca8ae) |
| Qwen3.5 0.8B Q4_K_M and F16 projector | Smaller replacement pair in `manifest.json` | [Model](https://huggingface.co/Qwen/Qwen3.5-0.8B) and [GGUF](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/tree/6ab461498e2023f6e3c1baea90a8f0fe38ab64d0) |
| all-MiniLM-L6-v2 | CPU retrieval | [Files and Apache 2.0 license](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41) |
| SD-Turbo | Local generation and image-to-image editing | [Model card](https://huggingface.co/stabilityai/sd-turbo) and [license at this revision](https://huggingface.co/stabilityai/sd-turbo/blob/b261bac6fd2cf515557d5d0707481eafa0485ec2/LICENSE.md) |

This project targets one person’s local evaluation. Check the linked terms before changing usage or redistributing weights. A new embedding model requires a planned reindex and backup. A new vision model needs a matching projector even if the API alias stays the same.
