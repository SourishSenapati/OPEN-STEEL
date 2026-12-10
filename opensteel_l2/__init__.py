"""
OpenSteel-L2 v2.0: Clean-Room Open-Source End-to-End Level 2 Steelworks Suite.
Covers the full integrated metallurgical process chain:
  Blast Furnace / EASyMelt H2 -> BOF / EAF Meltshop -> Continuous Caster (Solid Control)
  -> Reheating Furnace (Prometheus) -> 7-Stand Hot Strip Mill (PSC/FTC)
  -> Runout Table Laminar Cooling & Microstructure (CSC/MPM)
  -> Plant-Wide Off-Gas MILP Dispatch (Viridis) & GCP/Cooling Utilities.
"""

__version__ = "2.0.0"

from .gas_dispatch import (
    GasNetworkConfig,
    solve_gas_dispatch_milp,
    simulate_heuristic_dispatch,
    generate_sample_plant_profile,
)
from .furnace_thermal import (
    SlabConfig,
    FurnaceZone,
    simulate_slab_reheating,
    analyze_mill_delay_strategy,
    combustion_flue_loss,
)
from .iron_steel_thermo import (
    BlastFurnaceInput,
    solve_blast_furnace,
    sweep_easymelt_hydrogen_injection,
    EAFMaterial,
    EAFTargetGrade,
    default_indian_eaf_materials,
    optimize_eaf_charge,
)
from .plant_utilities import (
    VenturiScrubberInput,
    evaluate_venturi_scrubber,
    CoolingTowerInput,
    evaluate_cooling_tower,
)
from .continuous_caster import (
    CasterConfig,
    CoolingSegment,
    default_caster_segments,
    simulate_continuous_caster,
    mold_oscillation_diagnostics,
)
from .rolling_mill_psc import (
    HotMillConfig,
    solve_hot_mill_pass_schedule,
    misaka_flow_stress_mpa,
)
from .cooling_microstructure import (
    RunoutCoolingInput,
    solve_rot_cooling_and_mpm,
)
from .bof_secondary_met import (
    BOFConverterInput,
    solve_bof_static_blow,
    run_gas_historian_csv_audit,
)

__all__ = [
    "__version__",
    "GasNetworkConfig",
    "solve_gas_dispatch_milp",
    "simulate_heuristic_dispatch",
    "generate_sample_plant_profile",
    "SlabConfig",
    "FurnaceZone",
    "simulate_slab_reheating",
    "analyze_mill_delay_strategy",
    "combustion_flue_loss",
    "BlastFurnaceInput",
    "solve_blast_furnace",
    "sweep_easymelt_hydrogen_injection",
    "EAFMaterial",
    "EAFTargetGrade",
    "default_indian_eaf_materials",
    "optimize_eaf_charge",
    "VenturiScrubberInput",
    "evaluate_venturi_scrubber",
    "CoolingTowerInput",
    "evaluate_cooling_tower",
    "CasterConfig",
    "CoolingSegment",
    "default_caster_segments",
    "simulate_continuous_caster",
    "mold_oscillation_diagnostics",
    "HotMillConfig",
    "solve_hot_mill_pass_schedule",
    "misaka_flow_stress_mpa",
    "RunoutCoolingInput",
    "solve_rot_cooling_and_mpm",
    "BOFConverterInput",
    "solve_bof_static_blow",
    "run_gas_historian_csv_audit",
]
