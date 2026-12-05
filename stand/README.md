# Sanad stand for Galaxy A7 (2016) SM-A710F

Landscape desk stand for the always-plugged-in phone. Phone leans back 20 degrees (70 from the desk).

## Files
- `sanad-stand-usb-right.stl`: phone's USB end on your right (volume-key edge is down)
- `sanad-stand-usb-left.stl`: mirror copy, USB end on your left (power-key edge is down)
- `stand.py`: generates both STLs and `preview.png`. Change the parameters at the top and rerun:
  `uv run --with manifold3d --with trimesh --with numpy --with matplotlib python stand.py`
- `render.py`: preview renderer used by `stand.py`

## Fit (phone 151.5 x 74.1 x 7.3 mm)
- Stand is 110 mm wide, 79 mm deep and 68 mm tall. The phone's lower edge sits 14 mm above the desk.
- The slot is 8.5 mm (1.2 mm play). The front lip is 4.5 mm tall and holds only the USB half of the edge.
- Side keys: from 25 to 70 mm from the phone's top end, the ledge is 3 mm lower and has no lip. The first 25 mm overhang the stand. Nothing touches the keys.
- USB end overhangs 16.5 mm, so the plug goes straight out about 49 mm above the desk. Jack, speaker and mic are on that end and stay free.
- Top end overhangs 25 mm, so the rear camera and flash clear the stand by about 3 mm, and the top mic and front camera are free.
- Grooves on the back rest let warm air out from behind the old battery.

## Print settings
- **Orientation:** as exported, lying on its side (the triangular profile flat on the bed, 110 mm tall). Don't rotate it. This keeps layer lines along the load, so the lip and rest won't snap.
- **Supports:** none. The only overhangs are 1.2 mm groove ceilings.
- **Material:** PETG preferred, because it handles warmth from the charging phone better. PLA is fine if the room stays cool.
- **Layer height:** 0.2 mm, **walls** 3 perimeters (1.2 mm), **top/bottom** 4 layers
- **Infill:** 20 % gyroid (the solid model is about 143 cm3)
- **Brim:** 5 mm recommended (tall part with a narrow footprint)
- The slot fits the bare phone, without a case. For a case, raise `SLOT` in `stand.py`.
