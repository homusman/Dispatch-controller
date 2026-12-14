# Optional EV charger controller

- Add a separate **EV charging** instance alongside the existing stationary-battery controller. All entity bindings can be configured later; incomplete controllers cannot be enabled.
- Follow the native HAEO EV charge-power plan using a configured current/power number and charging switch, or start/stop buttons with charging feedback.
- Explicit opt-in: a new controller starts off. Persisted operator intent is restored after a restart. Editing bindings disables control until checked and re-enabled.
- Enforce configured current/power limits and the car ceiling, round down to supported limits, confirm the limit before start, and stop on pause/stale/invalid inputs where the actuator is reachable.
- Optional best-effort departure protection and a Charge now preference help meet the minimum without introducing a second economic optimiser.

Use with [unPlugged's Family EV Charging page and full setup/recovery guide](https://github.com/homusman/unPlugged-forecast/blob/main/docs/family-charging.md) and HAEO Homusman v0.7.9's optional EV maximum SoC input. Existing battery-controller behaviour is unchanged. No production settings or actuators are modified during installation.
