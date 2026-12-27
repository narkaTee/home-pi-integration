# Home Pi integration

Connect [Home Assistant](https://www.home-assistant.io/) to [Home Pi](https://github.com/narkaTee/home-pi) to use [Pi](https://pi.dev/) as an Assist conversation agent. Make it yours by giving each profile its own instructions, tools, and extensions.

Home Pi also provides AI Task entities for generating text, structured data, and images in Home Assistant automations. [Pi Roam](https://pi.dev/roam) is available as a preview backend for conversation agents only.

## Prerequisites

You need Home Assistant 2026.12.3 or later and one of the backends below. Make sure Home Assistant can reach the backend URL. Opening it in your browser does not guarantee that Home Assistant can reach it.

### Home Pi

Use Home Pi for conversation agents and AI tasks. Update the Home Pi app or standalone server before adding or reconfiguring the integration. Home Assistant checks that the backend is reachable and supports connection validation.

- **Recommended:** Install the [Home Pi app for Home Assistant](https://github.com/narkaTee/home-pi/tree/main/apps/home-pi).
- **Experimental:** Run the [standalone Home Pi server](https://github.com/narkaTee/home-pi/tree/main/apps/pi-server).

### Pi Roam (preview)

Pi Roam currently supports conversation agents only. Use either:

- The [Pi Roam app for Home Assistant](https://github.com/narkaTee/home-pi/tree/main/apps/home-pi-roam).
- A standalone [Pi Roam](https://pi.dev/roam) instance with the [Home Pi Profiles plugin](https://github.com/narkaTee/home-pi/tree/main/packages/pi-roam-home-pi-profiles).

Remote Pi Roam connections require HTTPS.

For either backend, make sure the profile you plan to use has a model configured for the feature you want.

<!-- ha-marketplace:exclude-start -->
## Installation

In Home Assistant, go to **Settings → Marketplace** and add [this repository](https://github.com/narkaTee/home-pi-integration) using **Add from link**. Adding a custom repository requires an administrator account and a GitHub connection in the Marketplace. Open the **Home Pi** listing and select **Install**.

[![Open Home Pi in your Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=narkaTee&repository=home-pi-integration&category=integration)
<!-- ha-marketplace:exclude-end -->

## Configuration

1. In Home Assistant, go to **Settings → Devices & services → Add integration** and search for **Home Pi**.
2. Choose **Home Pi** or **Pi Roam** and enter the server URL that Home Assistant can reach. If you use the Home Pi app, start with `http://local-home-pi:8099`.
3. Open the service you just added and follow the steps for your backend below. All entities on that service share the server URL.

### Home Pi

Choose **Add conversation agent**, **Add AI Task**, or **Add AI Task Image**. Give the entity a name and enter the ID of an existing Home Pi profile.

If you want your conversation agent to control devices, see [Enable Assist device control](#enable-assist-device-control).

### Pi Roam (preview)

Choose **Add conversation agent** and pair it with a Pi Roam profile using a single-use Viewer invite. See [Pi Roam pairing preview](#pi-roam-pairing-preview) for the invite steps. AI Task entities are not available with this backend yet.

## Supported entities

### Conversation agent

Choose your Home Pi agent in [Home Assistant’s voice assistant settings](https://my.home-assistant.io/redirect/voice_assistants) to talk to Pi through Assist. For device control, see [Enable Assist device control](#enable-assist-device-control).

### AI Task

Use the **Generate data** action in an automation to write text or return specific fields, such as a summary and a priority. You can also attach an image, such as a camera snapshot, if your model supports image input.

### AI Task Image

Use the **Generate image** action to create images from a prompt. Your Home Pi profile needs an image generation model. You can include reference images if the model supports them. Home Assistant saves the result in Media.

## Enable Assist device control

For the Home Pi app:

1. Open the Home Pi web UI and go to **Settings → Server → Tool Bridge**. Select **Copy token**. The app generates and saves this token automatically.
2. Paste the token into the **Assist bridge token** field when adding or reconfiguring the Home Pi service. Leave it blank during initial setup if you want text conversations without device control.
3. Select your Home Pi conversation agent in Assist and expose the devices you want it to control.

If you rotate the token, copy the new token and reconfigure the Home Pi service. Home Assistant shows a Repair when Home Pi rejects the saved token. You can also select **Remove saved bridge token** in the reconfiguration form to disable device control.

Keep the app port private. To test that Pi handles the command, turn off **Prefer handling commands locally** in your Assist pipeline and try a command with an exposed test light.

## Pi Roam pairing preview

1. In Pi Roam, open your conversation profile’s settings. Under **Share**, create a **Viewer** invite for **one use**. Create it from the profile, not from the workspace.
2. In Home Assistant, open your **Pi Roam** service and choose **Add conversation agent**.
3. Paste the invite link. If Pi Roam uses a different address in your browser than it does in Home Assistant, paste only the token after `#`.

The paired agent can control devices exposed to Assist. To disconnect it, remove the **Home Assistant: <name>** entry from the profile’s **Share** list in Pi Roam, then remove the agent in Home Assistant.

With either backend, if the connection drops during an action, check whether it completed before trying again.
