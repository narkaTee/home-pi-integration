# Home Pi Assist integration

Add a Home Pi integration entry in Home Assistant and enter the app's internal URL and a profile ID. Add separate entries for different profiles. Existing entries without a profile ID use `default`.

Assist streams Pi's assistant text through the HA chat log. Pi executes any tools and keeps the conversation history on disk; HA does not run those tools or mirror their results. The integration keeps the HA conversation ID to Pi session ID mapping in memory, so a Core restart does not preserve that mapping.

The integration connects through the trusted HA internal network without a token. Do not expose the app port. The WebSocket disconnects after each Assist turn; a connection failure does not resubmit or cancel that turn.
