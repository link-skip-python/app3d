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

## Hands and holding things
Every human has five fingers per hand, with three joints each.
- `human_hand` shapes the fingers. Use a `preset` (RELAXED, OPEN, FLAT, FIST, GRIP, TRIGGER,
  POINT, PINCH, PEACE, THUMBS_UP), or set a curl per finger: `thumb`, `index`, `middle`, `ring`,
  `pinky`. A curl of 0 is straight, 1 is closed, and below 0 bends back. `spread` fans the fingers.
  `side` is L, R or BOTH. `keyframe` keys them; the `hand.<L|R>.<finger>` channels animate.
- **To put an object in a hand, use `human_hold`** with `object` (the human), `item` and `side`.
  Pose the arm first. It turns the object so its grip lies across the palm (a gun's grip goes in
  the fist, with the barrel along the hand), rests it on the palm, and attaches it so it follows
  the hand in every pose and frame. Then it closes each finger until it touches the object.
  `human_release` lets go.
- `human_grip` closes the fingers on an object that is already in the hand.
- `human_grip_check` says whether a hand really holds something: per finger it reports touching,
  the gap in mm, or "goes through it". The verdict is holding, not touching, loose or fingers
  inside. `human_hand_info` gives each palm's position and direction.
- **Do not assume an object is held because it is near a hand.** It usually floats beside the
  fingers, or the fingers pass through it. Tool results add a `GRIP CHECK` line whenever an object
  sits at a hand without being held. Fix it with `human_hold` or `human_grip`, then look with
  `render_views` and `objects=[item]`.
- The Hand Editor tab has the presets, a slider per finger, and Hold / Grip / Check buttons.

## Posing by goals
Give points, not angles. Euler angles per bone are easy to get wrong.
- `human_pose_preset` sets a ready-made pose that fits any body: STAND, T_POSE, HANDS_UP,
  HANDS_ON_HIPS, ARMS_CROSSED, WAVE, POINT, PHONE_CALL, THINKING, PROTECT_HEAD, CROUCH, SIT, KNEEL,
  AIM_PISTOL. Bent-leg poses keep the feet on the floor, so the human moves down.
- `human_reach` puts a hand (wrist) or foot (ankle) on a point. `limb` is arm.L, arm.R, leg.L or
  leg.R, and you give a `target` object or a `point`. `pole` is the way the elbow or knee points.
  It returns `short_by_m`, which is 0 when the hand or foot got there.
- `human_look_at` turns the head and neck towards an object or point. Another human means their face.
- `human_aim` points an arm at a target. Another human means their chest. If that hand holds a gun
  (from `human_hold`), its barrel goes on the target. `support=true` brings the other hand onto the
  gun. `miss_m` says how far off the aim is.
- `human_pose_mirror` copies one side to the other.
- Every one of these takes `keyframe`, the frame to key the changed bones at.
- The Pose Editor tab has the pose library, sliders per bone, and the same goals.

## Animating a person with actions
`human_act` keys a list of steps one after another, so you don't key bones by hand:
```
human_act object="Bob" steps=[
  {"walk_to": "Table"}, {"look_at": "Cup"}, {"pick_up": "Cup"},
  {"turn_to": "Ann"}, {"pose": "WAVE"}, {"wait": 24}]
```
- The steps are `walk_to`, `turn_to`, `pose`, `reach`, `look_at`, `aim`, `pick_up`, `release`,
  `hand` and `wait`. Any step can take `frames`, its length.
- `walk_to` stops at the edge of an object and uses the walk cycle. `gait` is WALK, JOG, RUN or
  SNEAK.
- `pick_up` leans down if it has to, reaches, closes the fingers, and lifts the object. The object
  stays where it lies until the hand gets there, then goes with the hand. The person must be within
  reach, so put a `walk_to` step first.
- `release` leaves the object where the hand lets go. Reach it to a table first.
- The result lists each step's frames. Look at a few of them with `render_views`.
- The Action Editor tab builds the same list with dropdowns and an Animate button.
