# OpenSteel-L2 v2.0

**Clean-Room Source-Available End-to-End Level 2 Steelworks Optimization Suite**

`OpenSteel-L2` is a transparent, inspectable, zero-license-fee Level 2 metallurgical and process optimization platform covering the complete integrated and secondary steelmaking route—from Blast Furnace ironmaking and BOF/EAF meltshops through Continuous Casting, Slab Reheating, 7-Stand Hot Strip Rolling, Runout Table Laminar Cooling & Microstructure Prediction, and Plant-Wide Off-Gas Energy Dispatch.

It is engineered from published first-principles metallurgy, heat transfer, fluid dynamics, and mathematical optimization so in-house steel plant engineers and independent EPC contractors can audit, tune, and shadow-deploy Level 2 models on their own plant historian data without proprietary software licensing or vendor lock-in.

---

## Integrated Steelworks Architecture (Clean-Room Level 2 Chain)

```mermaid
flowchart LR
    BF["1. Blast Furnace & EASyMelt H2<br/>(RAFT, Rist, CO2, Plasma)"] --> BOF["2. BOF Static Blow / EAF LP<br/>(Scrap/O2/Lime & Charge Cost)"]
    BOF --> CC["3. Continuous Caster<br/>(Enthalpy Shell & Met Length)"]
    CC --> RF["4. Reheating Furnace<br/>(Crank-Nicolson PDE & Scale)"]
    RF --> HSM["5. 7-Stand Hot Strip Mill<br/>(Sims/Hitchcock PSC & FDT)"]
    HSM --> ROT["6. ROT Cooling & MPM<br/>(Headers, Grain Size, YS/UTS)"]
    BF -.-> GAS["7. Off-Gas MILP Dispatch<br/>(BFG/COG/BOFG + Gasholders)"]
    BOF -.-> GAS
    GAS -.-> RF
    GAS -.-> UTIL["8. GCP Venturi Scrubber<br/>& Cooling Tower LSI"]
```

---

## Complete Module Map (8 Clean-Room Modules)

| # | Module File | Proprietary Level 2 Equivalent | Governing Physics & Mathematical Engine |
| :--- | :--- | :--- | :--- |
| 1 | `opensteel_l2/iron_steel_thermo.py` | `Paul Wurth BFXpert` & `EASyMelt` | Elemental Fe-C-O-H-N balance, **RAFT**, Rist ratios, top-gas $\eta_{\text{CO}}$, slag basicity ($B_2, B_4$), $\text{H}_2$ + electric plasma superheat sweep, plus **HiGHS LP** EAF scrap/DRI/HBI charge optimizer. |
| 2 | `opensteel_l2/bof_secondary_met.py` | BOF Static-Dynamic Blow & Historian Bridge | Thermal HM/scrap coolant balance, $\text{O}_2$ blow volume, burnt lime/dolomite basicity fluxing, recoverable BOFG energy, and **CSV Historian Shadow Audit** importer. |
| 3 | `opensteel_l2/continuous_caster.py` | `X-Pact Solid Control (SC)` | 1D explicit enthalpy-method solidification march tracking shell thickness $s(z)$, metallurgical length $z_{\text{met}}$, unbending ductility trough ($700\text{--}900^\circ\text{C}$), and sinusoidal mold negative strip time $t_n$. |
| 4 | `opensteel_l2/furnace_thermal.py` | `X-Pact Prometheus` / `DFC` | 1D implicit Crank-Nicolson PDE slab conduction ($k(T)$, $c_p(T)$ with $\alpha\text{-}\gamma$ phase-change enthalpy), Wagner parabolic scale kinetics, mill-delay setback optimization, and combustion flue loss. |
| 5 | `opensteel_l2/rolling_mill_psc.py` | `X-Pact PSC` & `FTC` | Misaka high-temperature flow stress, iterative Hitchcock roll flattening, Sims roll force & drive torque, elastic mill-stretch AGC roll gap compensation, and inter-stand thermal balance across F1–F7. |
| 6 | `opensteel_l2/cooling_microstructure.py` | `X-Pact CSC` & `MPM` | Runout Table laminar water-curtain cooling header solver + ferrite/pearlite/bainite transformation kinetics + Hall-Petch/Pickering YS, UTS, elongation, and IS 2062 grade qualification. |
| 7 | `opensteel_l2/gas_dispatch.py` | `Viridis Dispatch` / `Viridis Grids` | Multi-period **HiGHS MILP** optimizing BFG, COG, and pulsed BOFG gasholders, stoves, furnaces, coke ovens, and CPP boiler dispatch under Time-of-Use tariffs and minimum-NCV burner limits. |
| 8 | `opensteel_l2/plant_utilities.py` | GCP & Cooling Water Diagnostics | Calvert / Nukiyama-Tanasawa Venturi wet scrubber pressure drop & fractional particulate capture vs. CPCB limits; closed-loop cooling tower balance & Langelier Saturation Index (LSI). |

---

## Safety & Evidentiary Boundary

1. **Read-Only Level 1 PLC Boundary**: `OpenSteel-L2` runs strictly in **Level 2 Advisory / Shadow Mode** (ingesting historian CSV/JSON or read-only OPC-UA tags and outputting operator recommendations). It never writes to certified Level 1 PLCs, high-speed hydraulic AGC servo loops, or IEC 61511 Safety Instrumented Systems.
2. **Evidentiary Classification**: All 8 modules are **Tier 1 (Implemented)**, **Tier 2 (9/9 automated `pytest` tests passed locally)**, and **Tier 6 (First-Principles Engineering Verification)** against standard published metallurgical and chemical engineering formulations.

---

## Production On-Premise Deployment (Air-Gapped Plant OT DMZ)

`OpenSteel-L2` is packaged for real industrial deployment — **not a browser demo** — with zero external cloud dependencies:

1. **Installable Python Package (`pyproject.toml`)**:
   ```powershell
   pip install .
   opensteel-l2 --module all --excel-report samples\OpenSteel_L2_Sample_Plant_Audit.xlsx
   opensteel-l2 --csv-audit samples\steelworks_24h_historian.csv
   opensteel-server
   ```
2. **Read-Only Industrial OT Connectors**:
   * **Modbus TCP (`opensteel_l2/connectors/modbus_bridge.py`)**: Zero-dependency socket client implementing FC `0x03` / `0x04` (IEEE-754 float32 + int16/uint16). Write function codes are intentionally absent.
   * **OPC-UA (`opensteel_l2/connectors/opcua_bridge.py`)**: Externalized JSON tag mapping (`config/opcua_tag_map.example.json`) for Siemens WinCC, Kepware, ABB 800xA, or Honeywell Experion with hard read-only guard (`write_enabled=false`).
3. **Production REST API v1, Auth, Audit Ledger & Grafana Metrics (`opensteel_l2/api_server.py`)**:
   * Versioned endpoints: `/api/v1/health`, `/api/v1/metrics` (**Prometheus exposition format** for Grafana), `/api/v1/audit/runs`, `/api/v1/audit/verify`, `/api/v1/report/excel` (6-sheet `.xlsx` download), and `/api/v1/{gas,bf,meltshop,caster,furnace,mill,rot,utilities,chain}`.
   * **SQLite WAL-mode Audit Ledger (`opensteel_l2/storage.py`)**: Persists every shift run with solver latency and a **SHA-256 tamper-evident hash chain**.
   * **OT DMZ Security**: Set `OPENSTEEL_API_KEY` to enforce Bearer token authentication on all POST/audit/report endpoints; all engineering parameters are bounds-checked (HTTP `422` on physical violations).
4. **Container & Linux Service Deployment**:
   * Hardened non-root **Docker / Compose** (`Dockerfile`, `docker-compose.yml`) with read-only root filesystem, persistent `/data` SQLite volume, and automated `/api/v1/health` checks.
   * Hardened **Linux `systemd` unit** (`deploy/opensteel-l2.service`).

---

## Verification

```powershell
py -m pytest -v
```
All **13 automated unit and integration tests** pass locally (`9` metallurgical physics/optimization tests + `4` production stack tests covering live Modbus TCP loopback polling, OPC-UA write-guard auditing, SQLite SHA-256 tamper detection, REST API v1 auth/validation/metrics, and `.xlsx` report generation).

---

## Author & License
Authored by **Sourish Senapati** (Department of Chemical Engineering, Jadavpur University, Kolkata). Licensed under the custom source-available terms in `LICENSE`. Commercial, production, and industrial operational use requires separate written permission.
