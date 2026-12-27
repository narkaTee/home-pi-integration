# Home Pi integration

Choose **Add service** on the Home Pi integration page and enter the server URL and optional Assist bridge token. Then choose **Add conversation agent**, **Add AI Task**, or **Add AI Task Image** on that service to create an entity with its own name and profile. Add more entities to the same service without reentering the connection details.

The Home Assistant app seeds `conversation` and `ai-task`. For a standalone pi-server container, enter its URL in the service and select an existing profile ID, such as `default`, for each entity.

## AI tasks

Select the entity in Home Assistant's **Generate data** action (`ai_task.generate_data`), or set it as the preferred data generation entity in Home Assistant. The action accepts text instructions and an optional structure. Home Pi checks structured results against the requested fields before returning them. Each call starts a fresh Pi session. To inspect its saved transcript, open the Home Pi web UI and select the task's profile.

Generate data accepts JPEG, PNG, GIF, or WebP attachments, including camera snapshots. Limits apply to the number of images and their combined size. The profile's model must accept image input. Images are sent to the configured model provider and can be stored in the Pi session transcript.

For **Generate image** (`ai_task.generate_image`), add an **AI Task Image** entity and select a profile with an explicit image provider and model in its Pi settings. The suggested profile ID is `ai-task-image`, but the app does not create it. The action accepts instructions and optional reference images when the model supports them. Home Assistant saves the result in Media. Home Pi also saves the request and outcome in a view only session.

Evaluation is not supported. AI tasks do not receive Home Assistant tools. Generate data can use Pi tools or extensions configured for its profile. Generate image calls the image model directly without running those tools or extensions.

## Conversation

Assist streams Pi's assistant text through the HA chat log. Pi keeps conversation history and tool results on disk. The integration keeps the HA conversation ID to Pi session ID mapping in memory, so a Core restart does not preserve that mapping.

With the bridge token configured, **Add conversation agent** and **Reconfigure conversation agent** offer a **System prompt** template. It applies to that Home Assistant agent, even when other agents use the same Pi profile. Clear the field to use Home Assistant's default voice instructions. Home Assistant still adds the Assist device context and rules separately.

## Enable Assist device control

1. Set a random **Assist bridge token** (`assist_bridge_token`) in the Home Pi app's configuration and restart the app.
2. Enter the same token when adding or reconfiguring the Home Pi service. An empty token keeps its conversation agents text only.
3. Select Home Pi as the conversation agent for your Assist pipeline. Expose a test light to Assist. To test that Pi uses the tools, turn off **Prefer handling commands locally** for that pipeline.

With the bridge token configured, the original Home Pi integration sends the complete Home Assistant system prompt on every turn. It uses the agent's instructions and Assist context in place of Pi's profile prompt. It also offers Home Assistant's Assist tools for the current turn. Home Assistant executes them with the original request's user, language and device context. Timer tools depend on the originating device's capabilities. Tools expire when the turn ends or its socket closes. Standalone Pi and browser turns do not receive these tools, and no MCP setup is required.

Do not expose the app port. The bridge token is used only on the trusted internal connection. A dropped connection does not replay the turn or tool calls. An action already sent to Home Assistant may have run even if Pi did not receive the result.

On the HAOS dev VM, use an exposed Demo light to verify an actual state change. Then use a timer capable satellite to verify that a short timer rings on the device that heard the request. A browser without a satellite device ID does not test that behavior.

## Pi Roam pairing preview

In Home Assistant, add a Home Pi service and choose **Pi Roam**. The HAOS dev VM uses `http://127.0.0.1:18799` from HA Core. For a remote Pi Roam server, use an HTTPS origin that HA Core can reach.

In Roam, open the **Home Pi Profile** settings. Under that profile’s **Share**, create a **Viewer** link for **one use**. Do not make the link from Global or workspace settings. In the Pi Roam service in HA, add the corresponding Conversation agent, AI Task, or AI Task Image. Paste the invite link if its address matches the service, or paste just the token after `#` if the browser and HA use different addresses.

HA checks that the invite opens a saved profile of the right type and saves only the resulting sign-in token on that pairing. Conversation pairings create an Assist entity that can control entities exposed to Assist. HA executes the tools over a WebSocket scoped to the paired profile. If the connection drops during an action, check its outcome before retrying. AI Task pairings are verified but do not create runnable entities yet. To disconnect, remove the `Home Assistant: <name>` entry from the profile’s **Share** list in Roam and remove the pairing in HA. An administrator can also end that identity’s sign-in in Roam.
