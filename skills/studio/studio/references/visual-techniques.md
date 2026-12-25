# Visual techniques

Read this when the product has a 3D or game picture.
It is a menu, not a to-do list.
Use it in stage 0 to ask the user which techniques they want, and in stage 3 to write them into the spec of the part that owns them.

## How to use the menu

1. Search the code first. Say for each term: already there, faked, or missing.
2. Show the user only the ones that are missing or faked. Say what they will see, from which distance, and what it costs.
3. Build each chosen one as a trial with its own switch and its own commit, so the user can refuse one and keep the rest.
4. Show before and after pictures of the same place, moment and camera. Add a film for what moves.
5. Measure the frame time on the weakest machine the user names, in the worst scene, with the switch off and on.
6. Nothing stays before the user approves the pictures.

Judge at the camera distance of the product.
A technique that shows only at two metres is wasted when the camera stands at forty.

## Surface

- **PBR materials** (physically based rendering): colour, roughness, metal and normal per surface, so one model looks right in every light. The base for the other surface and light techniques: set it up before those. Trap: light painted into the colour map; the picture then has two suns.
- **Normal mapping**: a texture that bends the light, so a flat surface shows folds, bricks and scratches. Cheap. Trap: a wrong green channel turns bumps into dents; strong maps look like dark bands.
- **Roughness map**: says where a surface is dull and where it shines. Cheap, and it helps to tell leather, steel and skin apart. Trap: one value for the whole model looks like plastic.
- **Procedural noise**: patterns from a formula, for ground, water, fog and dirt, without a visible repeat. Trap: many layers per pixel cost time; fine noise flickers far away, so fade it out with distance.
- **Subsurface scattering**: light that goes through skin, wax or leaves. For leaves and cloth, light from behind is the cheap part that shows most. Trap: true skin scattering is dear and shows only in close-ups.

## Light and shadow

- **Ambient occlusion**: darker corners where light hardly gets in. It puts things on the ground. Trap: too strong gives dirty outlines.
- **Soft directional shadows**: sun shadows whose edge gets softer with distance from what throws them. Trap: speckles and false patches on models. Look at faces and hands from near, in the lowest sun.
- **Fresnel**: a surface mirrors more when you look along it than when you look straight at it. Water and glass need it. Trap: too strong on everything, and all looks wet.
- **Rim light**: a bright edge that lifts a figure off its background. Trap: on many small figures it is noise; keep it for the selected one or the hero.
- **Emissive bloom**: a soft glow in the picture around very bright points. It does not light the things beside them; that needs a real lamp. Trap: a low threshold makes snow, sand and sky glow.
- **ACES filmic tone mapping**: squeezes very bright light into the range of the screen, like film. Choose the tone mapping before the colours are approved. A later change shifts every colour the user has said yes to.

## Air and water

- **Volumetric fog**: fog with depth, in which light beams show. Good for the mood of single scenes. Trap: it hides what the player must see; keep it low and thin, and check that nothing of it stays in the next scene.
- **Water caustics**: the moving net of light on the bed of shallow water. Cheap as a moving pattern laid on the bed; dear when it is worked out from the real waves. Only with a clear sun, and fading out in deep water. Trap: it shows hidden ridges and seams of the bed.
- **Planar reflection**: a true mirror on a flat surface. It draws the scene a second time: use a small picture and leave out small things. Trap: it can show what the rules hide, such as an enemy in the fog of war.
- **Buoyancy**: floating things rise, sink and tilt with the waves. Take the height of the water at three or four points under the hull, from the same formula that draws the waves. Trap: a second formula; the ship then swims beside its own water.

## Movement and breaking

- **Cloth simulation**: cloth that hangs, swings and touches the body. True simulation only for a few heroes. For crowds: wind and step in the vertex shader, with a painted weight that is zero where the cloth is fixed. Trap: cloth that cuts through the body.
- **Inverse kinematics**: the place of a hand or foot is given, and the joints of the limb are worked out from it. For feet on a slope and hands on a tool. Set limits per joint, or elbows bend backwards. Bake the result only for a fixed pose that many figures share; another slope, tool or body needs its own. Trap: a right hand position with an impossible arm behind it. Look at the whole limb from shoulder to finger, from the front, both sides and above.
- **Voronoi fracture**: a model is cut into random cells that fall apart. Cut it beforehand, not in play, and give the inside its own material. Trap: too many pieces with physics; let them fall by formula, sink and disappear. The rules of the game must not depend on them.

## Speed

- **GPU instancing**: many copies of one model in one draw call, each with its own place, colour and moment. The base for crowds, plants and arrows. Trap: one group is hidden or drawn as a whole, so split big maps into fields.

## In the spec

Give each chosen technique: the part that owns it, the switch, the scenes where it is on, the limit in milliseconds, a check that fails when it breaks, and the list of pictures for the user.
Two techniques that change the same shader belong to one lane, or go one after the other.
