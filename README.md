# HueForge Export for FilaMan

Turns the filaments you own in FilaMan into a HueForge filament library, with brand, name, color, material and transmission distance (TD).

## Install

In FilaMan, open Admin, Plugins, Upload ZIP and choose `hueforge_export-<version>.zip`. "HueForge Export" appears in the menu.

## What is exported

- One entry per filament that has a spool that is not Empty or Archived.
- Brand is the manufacturer plus the filament's subgroup ("Sunlu Matte"). You can change it per filament on the page.
- Filaments without a TD or a color, and multicolor filaments, are listed but not exported.

TDs are typed on the page or filled from a HueForge library file. They are stored in the filament's custom fields (`hueforge_td`, `hueforge_brand`, `hueforge_skip`) and survive removing the plugin.

## Automatic updates

Turn on "Automatic updates" and add the address in HueForge under Filaments, Manage Community Sources. The address contains a secret, because HueForge cannot sign in. "New address" revokes the old one.

HueForge 0.9.4.5 accepts the address. It keeps its own Owned marks for community sources, so the hosted library publishes every filament as not owned. The downloaded file still says owned. Mark each one once and HueForge remembers it. HueForge needs a restart to load a downloaded update.

## Develop

`PYTHONPATH=. pytest tests` runs the converter tests. `scripts/build.sh` builds the ZIP. Publishing a release with a tag such as `v0.1.2` builds the ZIP and attaches it. The tag must match the version in `plugin.json`.

## Compatibility

Tested on FilaMan 3.14.0 with HueForge 0.9.4.5. This is an independent project, not affiliated with HueForge or FilaMan.

## License

MIT
