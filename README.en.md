# <img src="apps/studio-web/assets/icon-64.png" width="32" height="32" alt=""> PhotoStudio

**Bring multiple photographs of the same scene together into one finished image.**

PhotoStudio is a local photography workbench for alignment, stacking, exposure fusion, panoramas and multi-view reconstruction. Review each stage, inspect the common crop, compare with the originals, and export a separate file without overwriting the source images.

## Get PhotoStudio

**[Interactive Intro](https://burntroses.github.io/PhotoStudio/)** · **[Browser workbench](https://burntroses.github.io/PhotoStudio/photo.html)** · **[Desktop downloads](https://github.com/BurntRoses/PhotoStudio/releases/latest)** · [简体中文](README.md)

[macOS · Apple silicon](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-macOS-arm64.dmg) · [Windows · x64](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-Windows-x64-Setup.exe) · [Offline HTML](https://burntroses.github.io/PhotoStudio/PhotoStudio-Browser.html) · [Setup](docs/operations/DESKTOP.md)

| Edition | Use |
| --- | --- |
| Browser | Single-image adjustments, average stacking, star trails, original comparison and full-size export. Offline HTML available. |
| Desktop | RAW, 16-bit TIFF, automatic alignment, focus stacking, panoramas and 3D reconstruction. COLMAP is required for reconstruction; see the desktop guide. |

## Features

- **Multi-image composites:** Choose focus stacking, exposure fusion, averaging or star trails according to the capture method.
- **Reviewable workflow:** Inspect alignment, shared crop and the composite before exporting.
- **Original comparison:** Compare details in a split view and export a new file without modifying the originals.
- **Multi-view reconstruction:** Generate 3D results from photos of different viewpoints. Closed meshes are exported only when closure and coverage checks pass; otherwise, the point cloud is retained.

## See it in action

![PhotoStudio desktop workbench showing the original ring photo above a six-frame focus stack](docs/images/focus-stack.webp)

**Try the ring in the screenshot.** Import [six photos taken at different focus distances](https://github.com/cmcguinness/focusstack/tree/4159421da9503b6a75de1cc4003e6b9ebd3e5ee8/Input) and choose **Focus Stacking**. Check the alignment and shared crop before stacking. Drag the comparison divider across the ring to inspect the stones and the back of the band.

## Photography workflows

- **Macro and product shots:** Blend different focus distances to keep the front and back of a small subject sharp.
- **Sunrises and backlit landscapes:** Merge bracketed exposures to keep detail in both the bright sky and the dark foreground.
- **Night sky and Moon:** Stack a fixed-camera sequence into star trails, or combine multiple lunar frames for a cleaner image.
- **Wide scenes and multiple angles:** Stitch a panorama, make a 360° sequence, or reconstruct a 3D model from photos taken around a subject.

[Developer docs](docs/README.md) · [MIT license](LICENSE) · [Third-party notices](docs/operations/DESKTOP_THIRD_PARTY.md)

Ring photos: Charles McGuinness ([Apache-2.0](apps/studio-web/intro/LICENSES/focusstack-Apache-2.0.txt)), resized, aligned, cropped and stacked.

## If macOS prevents the app from opening

The desktop build has not been notarized by Apple. Gatekeeper may report that the developer cannot be verified or that the app is damaged. Verify that the installer came from this project's official release. The source is public and photo processing runs locally.

Install the app in Applications, attempt to open it once, then choose **Open Anyway** in System Settings → Privacy & Security, if available. If the option is unavailable and you trust the official download, run:

```sh
xattr -dr com.apple.quarantine "/Applications/PhotoStudio.app"
```

This removes the quarantine attribute from this app only, without disabling system-wide protection. If the app still reports damage, download a fresh copy. Do not override an explicit malware warning. [Apple Support](https://support.apple.com/en-us/102445).
