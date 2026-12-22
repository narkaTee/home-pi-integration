# Home Pi Assist integration

Add a Home Pi integration entry in Home Assistant and enter the app's internal URL and a profile ID. Add separate entries for different profiles. Existing entries without a profile ID use `default`.

Assist streams Pi's assistant text through the HA chat log. Pi keeps conversation history and tool results on disk. The integration keeps the HA conversation ID to Pi session ID mapping in memory, so a Core restart does not preserve that mapping.

## Enable Assist device control

1. Set a random **Assist bridge token** (`assist_bridge_token`) in the Home Pi app's configuration and restart the app.
2. Enter the same token when adding or reconfiguring the Home Pi integration. An empty token keeps it text only.
3. Select Home Pi as the conversation agent for your Assist pipeline. Expose a test light to Assist. To test that Pi uses the tools, turn off **Prefer handling commands locally** for that pipeline.

The integration offers Home Assistant's Assist tools for the current turn. Home Assistant executes them with the original request's user, language and device context. Timer tools depend on the originating device's capabilities. Tools expire when the turn ends or its socket closes. Standalone Pi and browser turns do not receive these tools, and no MCP setup is required.

Do not expose the app port. The bridge token is used only on the trusted internal connection. A dropped connection does not replay the turn or tool calls. An action already sent to Home Assistant may have run even if Pi did not receive the result.

On the HAOS dev VM, use an exposed Demo light to verify an actual state change. Then use a timer capable satellite to verify that a short timer rings on the device that heard the request. A browser without a satellite device ID does not test that behavior.
