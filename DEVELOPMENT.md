# Integration development

Develop the integration through the [Home Pi repository](https://github.com/narkaTee/home-pi), where it is checked out as the `ha-integration/` submodule. This separate repository is used to publish the integration through the Home Assistant Marketplace.

## Protocol schemas and fixtures

Edit the source schemas and JSON fixtures in the [Home Pi protocol package](https://github.com/narkaTee/home-pi/tree/main/packages/protocol). With the integration submodule initialized, run `npm run generate -w @home-pi/protocol` from the Home Pi repository root. Do not edit the generated copies here directly.

## Brand artwork

The source SVG lives in [Home Pi's assets folder](https://github.com/narkaTee/home-pi/tree/main/assets). Run `./scripts/generate-brand-assets` from the Home Pi repository root to regenerate this integration's `brand/` PNGs. Do not edit the PNGs directly.

## Tests and checks

Coding agents should follow the [Home Pi development guide](https://github.com/narkaTee/home-pi/blob/main/DEVELOPMENT.md).
Humans can read on 🙃

If you are working in a standalone integration checkout, run these commands from its root with [uv](https://docs.astral.sh/uv/):

```sh
uv run --locked pytest
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked pyright
```

## Marketplace releases

1. Confirm that the standalone repository is public, has a description and topics, and has issues enabled. The Home Pi app repository is separate and is not submitted to the Marketplace.
2. Keep the minimum Home Assistant version in `hacs.json` aligned with the oldest version verified for the release. Set the version in `custom_components/home_pi/manifest.json` to match the release tag.
3. Wait for [Validate integration](.github/workflows/validate.yaml) to pass on the release commit on `main`.
4. Run [Release](.github/workflows/release.yaml) from `main`. Leave `source_sha` blank to release the current commit, or enter the full commit SHA pinned by Home Pi. Do not create the tag manually.
5. On a clean Home Assistant instance, use **Settings → Marketplace → Add from link** to install the release, set up a Home Pi conversation agent, and verify an Assist response. Test updating from the previous release when one exists.
6. For the first catalog submission, follow the [Marketplace catalog guide](https://contributors.home-assistant.io/marketplace/guides/catalog/) and include links to the release and passing validation runs.
