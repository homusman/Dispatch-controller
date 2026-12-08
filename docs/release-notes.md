# HAEO Dispatch Controller - native solar-shoulder export tracking

Corrects v0.2.13 Solar shoulder: ordinary Self-use could charge the Solis battery instead of selling the planned surplus. Shoulder mode now uses the manually verified Solis native `grid_export` service, targeting HAEO's planned export with the same export ceiling. Tesla continues to follow its HAEO battery target. Material battery export still uses explicit setpoints.

- Refresh native dispatch every 20 seconds with a 1-minute inverter failsafe.
- Stop native dispatch before mode changes, manual disable, plan fallback, actuator fault handling and integration unload. Failed releases stay visible and are retried even while disabled.
- New **Solis grid export target** and **Solis grid dispatch status** sensors, plus existing mode/reason diagnostics. Requests are not labelled as physically verified.
- Legacy Self-Use switch ON releases the old forced-power interface and heartbeat; native export tracking is a separate interface, so the switch alone does not identify the operating mode.
- Optional native-dispatch host and Modbus ID in Configure for installations with multiple Solis controllers. Single-controller selection works like the successful manual action.
- Requires compatible Solis native dispatch firmware/service. Unsupported or failed commands produce Error and stop handling rather than silently using ordinary Self-use.

Update through HACS and restart HA. Inspect Shadow mode and the positive-watt grid export target before enabling dispatch. Compare measured grid power to the target after enabling. No production commands were sent during development; automated tests use simulated states and services.
