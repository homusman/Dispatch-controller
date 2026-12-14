# HAEO Dispatch Controller

**HAEO owns the economic decisions.** This custom HACS integration translates HAEO battery power targets into Solis and Fronius commands. It does **not** implement proportional grid feedback, battery reallocation, or a second optimization loop.

## How it works

HAEO publishes its current optimized active-power targets for the grid, Leaf battery and Tesla battery. The dispatcher checks them every **20 seconds**, translates signs and units, and issues commands when the requested inverter setpoints change. This is a command reconciliation interval, **not** an independent control loop.

| Mode | Conditions | Solis / Leaf | Fronius / Tesla |
| --- | --- | --- | --- |
| **Solar shoulder** | Planned export, near-zero Solis target, no material Tesla discharge | Native Solis grid-export tracking of HAEO target | HAEO Tesla target, including charging |
| **Hold** | Both HAEO battery targets near 0 W, outside solar-shoulder operation | Forced 0 W | Forced 0 W |
| **Self-use** | Grid target within the configured switching threshold | Native Solis hardware self-use | HAEO's **Tesla** signed power target |
| **Arbitrage** | Grid target beyond the configured switching threshold | HAEO's **Leaf** signed target | HAEO's **Tesla** signed target |

Solar shoulder is evaluated before Hold, so a solar-surplus plan does not force both batteries to ignore actual load shortfalls. Otherwise Hold has priority when both battery targets are near zero. HAEO grid active power is **positive import / negative export**; HAEO battery active power is **positive discharge / negative charge**, in kW. Inverter actuator numbers use the same battery power sign, in W.

**Note:** In self-use mode, Solis operates autonomously and therefore may deviate from the optimized Leaf SoC trajectory. This is an explicitly chosen tradeoff; the dispatcher **does not** independently compensate for grid error. More accurate real-time load inputs and frequent HAEO reoptimization should reduce deviations. Fronius still follows the HAEO Tesla power target.

## Installation

In HACS, add `https://github.com/homusman/Dispatch-controller` as a custom Integration repository, download, restart Home Assistant, and add **HAEO Dispatch Controller** from Settings → Devices & services.

Configure these 12 entity mappings:

- HAEO planned grid active power, Leaf active power, Tesla active power (**kW**).
- Measured grid power, Leaf battery power, Tesla battery power (**W** or **kW**); set measured-sign selectors accurately.
- Actual Leaf and Tesla SoC (**%**, legacy mappings retained but not used for command limiting).
- Solis and Fronius signed-power Number actuator entities and Self-Use Mode Switch actuator entities.

Example HAEO sensor IDs (assuming the elements are named Grid, Leaf and Tesla): `sensor.grid_active_power`, `sensor.leaf_active_power`, `sensor.tesla_active_power`. Choose actual IDs rather than guessing.

## Editing configuration

Home Assistant → Settings → Devices & services → HAEO Dispatch Controller → **Configure**. The options flow lets you change all sensor mappings, sign conventions and actuator entities after installation. Settings changes reload the integration and restore the saved **Dispatch enabled** choice. If it was On, normal plan validation and dispatch resume. Do not confuse the hub/device screen with the integration entry's Configure button.

## v0.2.5 reload and mode-state fixes

- Fixed integration reload/unload on Home Assistant versions where `ConfigEntry.async_unload_callbacks` does not exist. Registered unload callbacks are managed by Home Assistant.
- In **Shadow**, the command sensors now preview the calculated setpoints so that Fronius/Tesla no longer appears unavailable merely because the dispatcher has not written a command. **Solis/Leaf has no numeric command in Self-use**, since its hardware loop is active; an unavailable command reading there is intentional.
- Status appends a concise switch-state mismatch when either actual Self-use switch differs from the planned mode, including when manually changed. The dispatcher subscribes to switch-state changes, so it can update the Shadow status or reconcile the live mode without waiting for its next regular 20-second tick.
- When Dispatch is enabled, a manually changed inverter mode is subject to automatic reconciliation; **switch Dispatch OFF before making intentional manual adjustments**. The disable action still requests 0 W hold by design.

## Controls and diagnostics

- **Dispatch enabled** switch: restores its saved operator choice; new installations start OFF. When disabled, the controller uses **Shadow** status to show the exact decision it would make, without writing to the inverters.
- **Dispatch mode**: Disabled, Hold, Self-use, Solar shoulder, Arbitrage, or Error.
- **Solis grid export target**: Positive export watts requested during Solar shoulder; unavailable outside that state. In Shadow this is a preview.
- **Solis grid dispatch status**: Native request/release status, refresh interval and failsafe. A successful service call does not verify physical tracking.
- **Dispatch decision reason**: Explains why the selected operating state applies.
- **Dispatch status attributes**: Include selected mode (also in Shadow), requested Solis control, actual Self-use switch state, dispatch-enabled state and shoulder battery entry/exit thresholds. The actual switch state is feedback from HA, not proof of physical inverter execution.
- **Dispatch status**: A concise human-readable summary including operating mode and intended power commands, any actuator clamps, or faults.
- **HAEO grid / Leaf / Tesla power**, measured grid power, and **Solis / Fronius command** sensors remain available for numeric comparisons.
- The six extra Fronius troubleshooting sensors from v0.2.1–v0.2.3 are no longer created. HA's entity registry may retain old unavailable entries; remove those through the entity registry if desired.

### Status examples

```text
Shadow | Solar shoulder | Solis grid export target 1000 W | Tesla -2000 W
Shadow | Self-use | Solis auto | Tesla +2200 W
Self-use | Solis auto | Tesla +2200 W
Arbitrage | Leaf +1800 W | Tesla -1000 W
Shadow | Arbitrage | Leaf +5000 W | Tesla +3000 W | CLAMP Leaf +6500→+5000 W
Hold | Leaf 0 W | Tesla 0 W
Error | tesla actuator unavailable: number.xxx | 0 W hold requested
```

Shadow mode performs the same actuator min/max evaluation as live mode, but makes **no inverter service calls**. The command sensor readings in Shadow are predictions, not evidence of a dispatched command. The clamp summaries show the actual requested setpoint when actuator limits apply. No SoC-based clipping is performed by the dispatcher; inverter/BMS protections remain authoritative.

## Mode transitions

The Configure page exposes **Grid deadband** and **Grid hysteresis** in watts.
Deadband defaults to 100 W and hysteresis defaults to 100 W, including for existing entries.
From startup, Hold or Self-use, Arbitrage requires planned import or export above
deadband plus hysteresis. Once in Arbitrage, the controller returns to Self-use at
deadband or below. At the defaults, a 150 W target stays in Self-use, 201 W enters
Arbitrage, and 100 W returns to Self-use. Setting hysteresis to zero restores a
single threshold. Solar shoulder is evaluated before Hold when export meets its threshold.

Mode selection uses the same hysteresis in Shadow and live operation. Stopping
dispatch or encountering an input or actuator error resets its mode memory.

On entry to Self-use, Solar shoulder or Arbitrage, the controller reasserts the Fronius/Tesla requested power target even if the Home Assistant Number already displays that setpoint. It avoids repeated writes when the displayed setpoint is unchanged. A successful HA service call doesn't prove that the inverter physically applied the request; verify actual battery power during commissioning.

## Safety and commissioning

This is experimental software, not an export limiter or a BMS safety controller.

- Initial state is **shadow mode** (Dispatch enabled OFF). Inspect the planned mode, power targets, units, and sensor sign conventions.
- Disable the old Battery Aggregator and any other automations writing to the same inverter entities.
- Confirm small power requests and all three mode transitions under observation. **Setpoint changes are no longer rate-limited by this dispatcher**; inverter/BMS hardware must enforce safe electrical limits.
- Dispatch values are clamped only to the Number actuator's exposed min/max. **No SoC interlocks are enforced here**: battery/inverter firmware must prevent unsafe charging or discharging and may allow 0%/99.9% recalibration. Configure battery operating reserves in HAEO or physical battery controls as appropriate.
- If an input becomes unavailable or a HAEO plan has not reported for over 15 minutes, the controller requests zero-power hold while enabled. Check actual inverter state: network/service errors may prevent these requests.
- Explicitly switching dispatch OFF requests zero-power hold on both batteries. Starting/restarting Home Assistant restores the saved enabled choice. A saved On resumes through normal plan checks; a new installation or unknown prior state remains OFF.
- Measured battery/grid power inputs remain available for diagnostics and sanity checks, but the dispatcher does not use their power errors to tune commands.

## Faster HAEO updates

HAEO is **event-driven**, not fixed to a five-minute interval: it optimizes when an input entity changes or the horizon crosses a time boundary, with debounce to combine nearby updates. Feed HAEO accurate, current load inputs and verify new optimization results are published often enough. A manual `haeo.optimize` service/action can request an immediate solve when needed.

Reference: [HAEO data-update documentation](https://github.com/hass-energy/haeo/blob/main/docs/user-guide/data-updates.md).

## Next mini-project

Improve the HAEO load forecast: separate baseline household load from unpredictable loads such as the EV charger; give HAEO the live changes to trigger economically informed replanning. Keep grid-error feedback in this integration **disabled/removed** unless a concrete control gap is demonstrated.



## Solar-shoulder load balancing

The dispatcher infers this state from planned powers, not time of day or a solar sensor. Entry requires export greater than grid deadband plus hysteresis, a Solis battery target within +/-80 W, and a Tesla discharge target no greater than 80 W. Tesla charging is allowed and its signed HAEO setpoint is retained. Once selected, shoulder operation continues while export exceeds the grid deadband, the Solis target remains within +/-160 W and Tesla discharge is at most 160 W. These battery bands are fixed; the existing grid settings control the export band. At the defaults, entry needs over 200 W export and exit occurs at 100 W or less. Crossing a battery band re-evaluates the ordinary Hold/Self-use/Arbitrage rules.

Solar shoulder uses `solis_modbus.solis_dispatch` with `mode: grid_export`, HAEO's planned export magnitude as both `power_watts` and `export_limit_watts`, and `failsafe_minutes: 1`. It refreshes every 20 seconds, so the inverter's own meter loop tracks export rather than the dispatcher correcting measured grid error. It does not force maximum battery discharge. Solis battery power can change to maintain that grid target, so its SoC trajectory may differ from HAEO's plan. Material planned battery export retains explicit setpoints. Solis cannot cover deficits when its battery or inverter limits prevent discharge. This change does not add a HA feedback loop, alter tariffs, or modify HAEO optimization.

The Solis battery-command sensor is intentionally unavailable in this state because no fixed battery power is commanded. Use Solis grid export target, Solis grid dispatch status and Dispatch mode/status/reason to distinguish native tracking from Hold, ordinary Self-use or an error. The legacy Self-Use switch stays ON to release legacy forced-power control and its heartbeat; ON does not mean ordinary Self-use while native dispatch is active. In Shadow these are proposed decisions; no commands are sent. Mode exits, explicit disable, invalid-plan fallback, actuator faults and integration unload request `solis_dispatch_stop` before other control. Failed releases remain visible and are retried, including while disabled; the inverter failsafe is the backup if HA or communication stops. No Solis polling changes are needed.

Native dispatch-capable firmware and the Solis integration service are required. Unsupported firmware is an Error with stop handling, not a silent fallback to ordinary Self-use. A single Solis controller can use the same automatic service selection as the successful manual test. With multiple Solis controllers, set **Solis native dispatch host** and **Modbus ID** in Configure to address the intended inverter; ambiguous service selection is rejected by the Solis integration. Keep other automations and manual native dispatch from competing with this controller. Stop dispatch before manual tests.

This replaces v0.2.13's ordinary Self-use implementation, which could divert saleable solar into battery charging. Actual export can still be limited by the inverter, battery, meter and site limits; compare measured grid power with the requested target.


## Fronius AC/DC command efficiency

The dispatch device exposes **Fronius AC/DC efficiency**, a persistent Number control. Enter a fraction from 0.5 to 1.0 (step 0.001); the default is 1.0. At 0.95:

- Discharge: AC command = positive HAEO DC target multiplied by 0.95. A +4000 W DC target requests +3800 W AC.
- Charge: AC command = negative HAEO DC target divided by 0.95. A -4000 W DC target requests approximately -4210 W AC after command rounding.

Conversion happens once before Fronius actuator bounds and 10 W rounding. Hold/stop stays zero. Solis commands, native grid-export targets, HAEO plan sensors and mode selection are unchanged. This is a constant power-conversion approximation; retain 1.0 if the target is already on the actuator's AC basis.

The value restores after restart/reload. Changing it refreshes Shadow predictions or reconciles live commands without reloading the integration. **Fronius adjusted target** shows the converted target before bounds/rounding; **Fronius command** shows the bounded rounded request. Dispatch status includes the original DC target and the multiplication/division when efficiency differs from 1.0. HAEO Tesla power remains the original plan value. Physical execution is still verified through measured sensors, not a service-call acknowledgement.

## Restart behaviour

Explicit Dispatch enabled choices persist across Core restart and integration reload. The first upgrade imports the previous switch state if Home Assistant has retained it; new installations and unknown prior states stay off. Confirm the switch and enable it once after upgrading if no previous state can be recovered. Shutdown safety writes do not erase a saved On choice. Valid/fresh plan and actuator checks still apply before commanding equipment.

## Family EV charging

Add an independent **EV charging** instance to configure vehicle inputs and charger controls as they become available. New controllers remain off until explicitly enabled. See [the family page and setup/recovery guide](https://github.com/homusman/unPlugged-forecast/blob/main/docs/family-charging.md).

