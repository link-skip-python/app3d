# How to make people: Rocketbox avatars and the Human Editor

Every `HUMAN` object walks, plays motion capture, poses and ragdolls. It can look like a plain
mannequin, like one of 115 real Rocketbox avatars, or like a body you shape with sliders.

## Real avatars (Microsoft Rocketbox, MIT)
1. `human_avatars` lists them; filter with `query` ("police", "fire", "business"), `sex` and `age`.
2. `human_avatar_add` with `name` (e.g. `"Construction_Male_03"`, or `"random"` with `sex` / `age`)
   adds a human wearing it at `location`. It is downloaded the first time (a few seconds).
3. Or put one on an existing human: `human_wear` with `body`. `body = "mannequin"` takes it off.

## Shaping a body (like MakeHuman)
- `human_shape` gives a human the **blank body** and sets sliders. `base` is `female`, `male`,
  `girl` or `boy`. Body sliders go from -1 to 1: `weight`, `muscle`, `chest`, `belly`, `waist`,
  `hips`, `shoulders`, `torso_length`, `neck_girth`, `neck_length`, `head_size`, `arm_length`,
  `arm_girth`, `hand_size`, `leg_length`, `thigh_girth`, `calf_girth`, `foot_size`.
- Data sliders come from measuring all 115 avatars. `average` goes from 0 to 1. `pc1` to `pc6`
  go from -3 to 3, and are the main ways the avatars differ.
- `like = "<avatar>"` shapes the body after a real avatar.
- `human_shape_sliders` lists every slider and the measured statistics.
- `human_set` changes height (metres) and `build`. Proportion sliders keep the height in step.
- `human_measure` gives tape measurements in cm (chest, waist, hips...) next to the avatar averages.

## Faces
Faces need a real body: an avatar or the blank body.
- `human_face` with `expression`: smile, laugh, surprise, angry, sad, disgust, fear, blink, wink,
  kiss, shout, tongue or neutral. Scale it with `amount`.
- Or set `values` from the 52 ARKit shapes (`jawOpen`, `eyeBlinkLeft`, `mouthSmileRight`...) and
  the 15 visemes (`viseme_aa`, `viseme_PP`...). `human_face_shapes` lists them all.
- Add `keyframe` to key the face. The `face.<shape>` channels animate, which you can use to
  blink or lip-sync.

## Check
Use `render_views` or `screenshot`. In the app, the **Human Editor** tab has every slider, the
measurements, look-alike avatars and the avatar gallery.
