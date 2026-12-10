# Model weights of the kp-canonicalization image

The local models the workers run, copied here by `scripts/split --weights` from a directory that
`scripts/fetch-models` filled. The list and each file's sha256 are
`src/kp_canonicalization/model-manifest.json`; the image build checks every file against it.
Paths are the manifest's. A file over 45 MiB is stored as chunks `<name>.part00`, `.part01`, ...
(cut as is, not compressed), which the build joins in name order.

| Component | Model | Source and revision | Licence stated by the source |
|---|---|---|---|
| `layout-heron@8f39ad3c` | docling layout heron (layout analysis) | Hugging Face `docling-project/docling-layout-heron` at `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8` | Apache-2.0 |
| `tableformer-accurate@v1` | TableFormer accurate (table structure) | Hugging Face `docling-project/docling-models` at `fc0f2d45e2218ea24bce5045f58a389aed16dc23` (tag v2.3.0), `model_artifacts/tableformer/accurate/` only | CDLA-Permissive-2.0, Apache-2.0 |
| `rapidocr-ppocrv6-small` | PP-OCRv6 small detection and recognition, with the mobile direction classifier (OCR) | ModelScope `RapidAI/RapidOCR` at v3.9.2, `onnx/` | Apache-2.0 |

The licences are read from the models' pages, not reviewed by a lawyer. The company approves
downloads from Hugging Face one model at a time. A group it approved is left out of this directory
(`scripts/split --leave-out <component>`) and downloaded into it, at the manifest's paths, before
the image build; the Dockerfile does not change, and a missing file fails the build. The OCR group
is on ModelScope, not Hugging Face, and stays here.
