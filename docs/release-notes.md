# HAEO Dispatch Controller - persistent Fronius AC/DC efficiency

Adds **Fronius AC/DC efficiency**, a Number control on the dispatch device. Default 1.0; range 0.5-1.0 with 0.001 steps. The single factor multiplies discharge targets and divides charge targets, converting HAEO DC battery power to the Fronius AC command basis.

At 0.95, +4000 W DC discharge requests +3800 W AC; -4000 W DC charge requests approximately -4210 W AC. Conversion precedes actuator clipping and rounding; zero Hold/stop stays zero. Solis commands, grid-export targets, original HAEO values and mode selection are unchanged.

The setting restores after restart/reload and updates Shadow/live commands when edited. New **Fronius adjusted target** sensor shows the conversion before bounds, with original/converted/command diagnostics in Dispatch status. No external entity mapping is required.

Update through HACS and restart Home Assistant. Inspect Shadow mode before enabling dispatch. Tests cover both conversion directions, clipping, persistence, invalid values and existing dispatch/failsafe behavior; no production commands were sent during development.
