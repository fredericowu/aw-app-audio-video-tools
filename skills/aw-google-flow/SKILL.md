---
name: aw-google-flow
description: "Generate video with Google Flow (Veo) through the shared Kali Playwright browser, then key or composite the result with the av_* tools. Covers the UI recipe (Create Video with a reference image, Animate Image), the approval prompts, downloading the signed video URL, the green-screen then key-over-background technique, prompt rules learned the hard way (identity, silence, no stray UI elements), and the failure modes. Use when asked to make a Veo/Flow video, replace a video background, or put a person from a reference into a new scene."
---

# aw-google-flow: Veo via the Flow UI (lessons learned)

Flow has no API in this workspace yet, so it is driven through the Kali
Playwright MCP (`mcp__aw-gateway__aw__kali__aw__playwright__browser_*`). The
owner is logged in to Google there. Each generation costs credits (24 per
8 s video), so confirm the owner asked for the generation before starting.

## 1. Pick the mode

| Goal | Mode | Why |
|---|---|---|
| Same person as a reference photo/frame | **Create Video** with "Add a reference" | The reference is used as an identity input. Best likeness. Single reference only. |
| Animate an exact still | **Animate Image** (start image + motion text) | Start frame is kept, but a small face in the start frame loses identity as soon as she moves. Not for likeness. |
| Exact pixels of the real person | Matting (RVM/MODNet) on the original, not Veo | Veo can only produce a look-alike. |

Never describe the person in the prompt. Send her as the reference and write
"The woman from the reference image". Descriptions made the model invent a
different woman.

## 2. UI recipe (Create Video)

1. `browser_navigate https://flow.google.com/`, click role button `Create Video`.
2. Click `Add a reference optional`, then `browser_file_upload` with the
   absolute path (files must live under `.tmp/playwright/` or another path the
   browser container can see).
3. Type the prompt into textbox `Describe the video you want`.
4. Click `Start generation`. The URL becomes `.../project/<id>`.
5. A "Generate 1 video, costing 24 credits?" prompt may appear
   (Approve / Always approve in project / Reject). Click `role=button[name="Approve"]`.
   It often needs a second click after a reload. Check with a count of
   `Approve` buttons after loading the project: if it is above 0, the video has
   NOT started.
6. A tile with a percentage means it is rendering. ~2 to 3 minutes.

## 3. Download the finished video

```js
async (page) => {
  await page.goto('https://flow.google.com/project/<id>');
  await page.waitForTimeout(5000);
  await page.getByRole('img',{name:'Generated video thumbnail'}).first().click();
  await page.waitForTimeout(4000);
  return await page.$$eval('video', v => v.map(x => x.currentSrc));
}
```

Then `curl -o out.mp4 "<signed flow-content.google URL>"` (URL is signed and
expires, fetch it right away; never log full signed URLs in comments).
Output is 720x1280, 24 fps, ~8 s, with Veo's own audio track.

## 4. Quirks

- A file chooser can stay pending after `run_code_unsafe` and block every
  other browser tool. Call `browser_file_upload` with the real path (or no
  paths to cancel). The generation usually still started.
- `run_code_unsafe` needs the form `async (page) => { ... }`.
- `browser_click` takes `target` (ref or selector) plus `element`.
- Opening a project later may show the old prompt gone or a pending approval.
  Re-check the Approve count before assuming it failed.
- One pending wake-up per run: use `schedule_wakeup` (about 150 to 170 s) to
  collect results instead of polling.

## 5. Transparent-background trick (green screen then key)

Veo has no alpha. Ask for a perfectly flat chroma green background
(#00B140), static locked camera, then key it over the new background with a
**green-dominance key in numpy/cv2**, not ffmpeg `chromakey` (that makes dark
blazers translucent):

```
d = g - max(r, b)
alpha = 1 - clip((d - 18) / (70 - 18), 0, 1)
blur alpha sigma 0.8
despill: g = min(g, max(r, b) + 6)
```

Composite over the new background (cover-fit to 720 wide, crop 1280 tall),
copy Veo's audio over. Note any bottom crop (nav bars) that this cut removes.
For frame sheets, sample 6 frames with `np.linspace(0, n-2, 6)` and look at
them before sending anything.

## 6. Prompt rules (each one came from a bad result)

Always include, in this order:

1. "The woman from the reference image" (no description of her).
2. Background: "perfectly flat solid chroma green (#00B140) filling the
   whole frame", vertical 9:16, static locked camera, duration.
3. The action, with start position and direction ("starts very small in the
   extreme top-left corner, then walks diagonally toward the camera, growing,
   ending close and centered, waist-up").
4. Props and effects ("glowing gold 3D 2027", confetti).
5. **Silence rule**: "she is completely silent, lips closed, a calm smile,
   she never talks, sings or mouths words, no dialogue, no voice, no
   narration". Without it she speaks to the camera.
6. **No stray UI rule**: "do not add any logo, icon, avatar, profile picture,
   circle, badge, app interface, phone frame, border or watermark; the corners
   are empty; the background stays pure flat green everywhere". Without it the
   model drew a round profile picture in the top-left (it read "Instagram logo"
   in the prompt as something to render). Do NOT mention the Instagram logo or
   page in the prompt at all; place the entrance with geometry only
   ("top-left corner of the frame").
7. Only allowed text: the prop and what she writes on the glass.

Other lessons:

- A prompt that names the real background (e.g. "from the Instagram logo")
  makes Veo paint it; the model cannot see the new background, so exact
  alignment with it is not achievable by prompting. Pin it by compositing, or
  use a start frame (Animate Image) at the cost of identity.
- A "fogged glass pane" often renders as a faint overlay in front of her
  rather than a real pane. "Fingertip writes on the fog" with droplets reads
  better than "pane".
- Variation strategy that worked: keep the reference and rules fixed, vary
  only the entrance verb (walks and jogs in / bounds and leaps in with a
  sparkle trail).
- Likeness ceiling: look-alike (hair, fringe, blazer, zigzag top, necklace),
  not pixel-exact. Tell the owner so.

## 7. Delivery checklist

Check every sheet for: stray avatar or icon in the corners, any speech (open
mouth), same woman as the reference, entrance from the requested corner,
writing visible, background fully keyed (no green haze), bottom crop. Send the
keyed video plus the sheet with honest notes about each.

## Agents

For matting the original video (the "exact pixels" row above) use the `audio-video-matting` agent; for plain ffmpeg work use `audio-video`. There is no `audio-video-veo` agent yet (no Veo API credential exists); Veo stays a manual Flow-UI recipe as described here.

## API route (no browser)

The same Veo models are reachable without the Flow UI through `av_veo_generate` / `av_veo_status` /
`av_veo_download` (Gemini API, key in the app's secret store; see `aw-audio-video-tools`). Differences
from this UI recipe: billing is pay-per-use on the API key, not the Google subscription credits; there
is no Flow project or scene UI; and reference images for subject consistency are the API's
`reference_images` (up to 3, 8 s). Use the API route when a key is configured and unattended or repeated
generation is wanted; use the UI route when the credits should be spent or the API refuses the request.
