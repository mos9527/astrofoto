# astrofoto

My Astrophotography (and, regular Photography) tools, for use with my Sony α7 V (`ILCE-7M5`)

For the Python API, processing details and development setup, see [DEVELOPER.md](https://github.com/mos9527/astrofoto/blob/main/DEVELOPER.md).

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and a version of [darktable](https://www.darktable.org/install/) that can open your camera's ARW files (via `darktable-cli`).

```bash
uv tool install astrofoto
```

## Tools

### moonstack

Stacks N RAW shots of The Moon and optionally enhances the details in post, including Color Grading. 

![moonstack](./images/moonstack.png)

*Image: `moonstack` output, taken with Sony A7V + Tamron 150-500mm F5-6.7 Di III VC VXD at 443mm, F6.3, 1/1000 shutter with 7 stacked source RAWs*

Use the command line for more information.
```bash
astrofoto moonstack --help
```

#### Notes
- Avoid motion blurs and over exposure. Use a **HIGH** shutter speed and just enough ISO
- ...And yes, you can do this handheld. Shoot in **BURST** mode if you don't trust your hands.
- This script is quite forgiving with the source images, but *do* cherry pick your shots for best results!
