# HAEO Dispatch Controller — restore operator enabled state

Persists explicit enable/disable choices independently of Recorder and restores them before dispatch starts after restart or integration reload. On the first upgrade it migrates the existing HA switch state; a new install, unavailable prior state or saved Off stays disabled. Runtime input/actuator safety checks and fallbacks still apply. Shutdown safe-stop does not overwrite the operator’s saved On intent. Storage failure prevents enabling.

Logs enable/disable, restoration, fault changes and recovery. Repeated identical input faults no longer flood the log every 20 seconds; the fault remains visible in diagnostic state and fallback handling still runs each tick.

Update through HACS and restart Core. Confirm the Dispatch enabled switch after the first upgrade. No production installation is performed automatically.
