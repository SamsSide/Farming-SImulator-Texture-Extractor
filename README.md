# FS25 Texture Combination Extractor

A desktop tool for Farming Simulator 25 that scans a map directory, reads every `.i3d` file, and copies related texture sets (diffuse, normal, gloss, specular, height, etc.) into named subfolders — so you can quickly browse and reuse the tileable surface textures from any FS25 map.

> **This tool is intended for personal map-making projects only.**
> Do not use it to redistribute or repurpose textures from maps you do not own.
> Always respect the licensing and terms of use of any third-party content.

---

## Features

- Parses all `.i3d` files recursively under a chosen map directory
- Extracts only **tileable** (seamlessly repeating) textures — foliage, billboards, and alpha meshes are excluded
- Skips mask maps and alpha maps
- Automatically pairs a diffuse texture with its matching normal / gloss / specular / height maps (searches sibling files on disk if not explicitly referenced in the `.i3d`)
- Eliminates content-identical duplicates using MD5 hashing — same texture under different filenames is stored only once
- **Post-extraction review mode**: cycle through every extracted combination, see thumbnail previews of each texture, and delete the ones you don't need
- Dark-themed GUI, no command-line required

---

## Requirements

- Python 3.10 or later
- Dependencies listed in `requirements.txt`

Install all dependencies with:

```
pip install -r requirements.txt
```

---

## Usage

```
python fs25_texture_extractor.py
```

1. Click **Browse…** next to *Map Directory* and select the root folder of an FS25 map (the folder that contains the `.i3d` files).
2. Click **Browse…** next to *Output Directory* and choose where extracted textures should be saved.
3. Click **Extract Textures**. Progress is shown in the log panel.
4. Once extraction finishes, click **Review Results** to open the review mode — use **Prev / Next** to cycle through combinations and **Delete** to remove any you don't want to keep.

You can also click **Review Existing Output** at any time to review a folder from a previous extraction run.

---

## Output structure

Each extracted combination gets its own subfolder named after the material:

```
output/
  concrete_wall/
    concrete_wall_diffuse.dds
    concrete_wall_normal.dds
    concrete_wall_gloss.dds
  asphalt_road/
    asphalt_road_diffuse.dds
    asphalt_road_normal.dds
  ...
```

---

## License

MIT — see [LICENSE](LICENSE) for details.
