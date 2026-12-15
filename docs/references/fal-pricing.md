# Picture prices: ours, and fal.ai's for comparison

ChatLPT charges its own price for a picture (D38), because fal's list price for the default model is a quarter
of what the network asks. The price is per megapixel, rounded up, in
[`config/pricing/`](../../config/pricing/).

| Picture app | Network asks, per request | A sale may need two (T13) | Customer pays |
| --- | --- | --- | --- |
| `text-to-image`, the default (`flux-2-klein-4b.json`) | $0.02 (2026-12-15) | $0.04 | **$0.05** |
| `comfystream/fal-flux-schnell` (`fal-flux-schnell.json`) | about $0.003 (2026-10-19) | $0.006 | **$0.0075** |

Both are two and a half times one request. `text-to-image` draws 512×512 whatever the preset
([orchestrators.md](orchestrators.md)), so each picture is one megapixel.

Each price file names the runner app it is for (`app`) and the format that app speaks (`api`). With pictures
on, ChatLPT does not start unless they are `CHATLPT_IMAGE_APP` and `CHATLPT_IMAGE_API`. A price file of your
own needs both fields.

## fal's FLUX.1 [schnell]

Observed on **2026-10-19** at <https://fal.ai/models/fal-ai/flux/schnell>: "Your request will cost
**$0.003 per megapixel**. Images are billed by rounding up to the nearest megapixel."

The network's price for `comfystream/fal-flux-schnell` on ai1.eliteencoder.net was a fixed
1,250,342,569,331 wei per run, about $0.0030, on 2026-10-19.

## fal's FLUX.2 [klein] 4B

Observed on **2026-11-18** at <https://fal.ai/models/fal-ai/flux-2/klein/4b>: "Price: **$0.005 per
megapixels**". The page states no rounding rule. fal's "base" variant of
the model is a different product at $0.009 per megapixel; the runner on `ai1` names
`black-forest-labs/FLUX.2-klein-4B`, the distilled model.

The network's price for `text-to-image` on ai1.eliteencoder.net was a fixed 11,125,095,244,150 wei per run,
about $0.02, on 2026-11-18, and $0.02 on 2026-12-15. The runner sometimes refuses a first request and draws
the second, and both are paid (T13).
