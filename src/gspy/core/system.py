# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

#    http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# Authors
#   Wilfried Visser
#   Oscar Kogenhop

import numpy as np
import pandas as pd
import math
import os
import cantera as ct
import matplotlib.pyplot as plt
import cantera as ct
from pathlib import Path
from scipy.optimize import root
import gspy.core.constants as c
from gspy.core.ambient import TAmbient
from gspy.core.gaspath import TGaspath
from gspy.core.heatsink import THeatsink
from gspy.core.base_component import TComponent
from gspy.core.shaft_component import TShaftComponent
from gspy.core.constants import OUTPUT_BREAK_ROW
# ???
from scipy.optimize import OptimizeResult

DEFAULT_YAML = "jetsurf.yaml"
DEFAULT_VERBOSE = True

class TSystemModel:
    def __init__(self,
                model_name: str | None,
                *,    # force optional parameters passing by name
                model_file: str,
                cantera_yaml_filename: str = DEFAULT_YAML,
                verbose: bool = DEFAULT_VERBOSE,
                sys_enable_liquid_water : bool = False,
                ambient_station_nr = 'a',
                ambient_output_species = None,
                ambient_heatpaths = None,
                debug_output: bool = False
                ):

        self.VERBOSE = verbose
        self.debug_output = debug_output

        self.initialized = False
        self.model_name = Path(model_file).stem if model_name is None else model_name
        self.params = {}
        self.point_time = 0

        # Default to this file's folder if caller doesn't provide a root
        project_dir = Path(model_file).resolve().parent

        # Paths relative to the chosen model root
        self.data_dir_path = project_dir / "data"
        self.maps_dir_path = self.data_dir_path / "maps"
        self.input_dir_path = project_dir / "input"
        self.output_dir_path = project_dir / "output"
        self.fluid_props_dir_path = self.data_dir_path / "fluid_props"

        # initialize Cantera gas properties model
        # 1) Try project-local YAML
        project_yaml = self.fluid_props_dir_path / cantera_yaml_filename

        if project_yaml.is_file():
            use_yaml = project_yaml
        else:
            # 2) Fall back to GSPy root: .../GSPy/data/fluid_props/
            gspy_root = project_dir.parent.parent
            global_yaml = gspy_root / "data" / "fluid_props" / cantera_yaml_filename

            if global_yaml.is_file():
                use_yaml = global_yaml
            else:
                raise FileNotFoundError(
                    f"Could not find Cantera YAML.\n\n"
                    f"Tried project-local:\n  {project_yaml}\n\n"
                    f"Tried global fallback:\n  {global_yaml}"
                )

        self.cantera_yaml_filename = cantera_yaml_filename
        self.cantera_yaml_path = use_yaml
        self.vprint(f"Using Cantera YAML file {use_yaml}")
        self.gas = ct.Solution(str(use_yaml))

        self.high_gas_fidelity = False

        #  moved from constants
        # Mole fractions from the Air_composition table
        self.air_X = self._normalize({
            sp: x
            for sp, x in c.air_composition_moles_array
        })

        # mass fractions via Cantera gas from the mole composition
        self.gas.TPX = c.T_standard_ref, c.P_standard_ref, self.air_X
        Y = self.gas.Y
        self.air_Y = {
            sp: Y[self.gas.species_index(sp)]
            for sp in self.air_X
        }

        s_air_composition_moles = ''
        s_air_composition_mass = ''

        for species, molefraction in self.air_X.items():
            if s_air_composition_moles != '' :
                s_air_composition_moles = s_air_composition_moles + ', '
            s_air_composition_moles = s_air_composition_moles + species + ':' + str(molefraction)
        for species, massfraction in self.air_Y.items():
            # m_total = m_total + massfraction            should be 1.0 !
            if s_air_composition_mass != '' :
                s_air_composition_mass = s_air_composition_mass + ', '
            s_air_composition_mass = s_air_composition_mass + species + ':' + str(massfraction)

        #  not used at the moment, but could be useful for diagnostics, output etc.
        # Accessing the tuple for 'O2' (finding the tuple by its first element)
        # O2_tuple = next(item for item in Air_composition if item[0] == 'O2')
        # CO2_tuple = next(item for item in Air_composition if item[0] == 'CO2')
        # AR_tuple = next(item for item in Air_composition if item[0] == 'AR')
        # N2_tuple = next(item for item in Air_composition if item[0] == 'N2')

        # air_O2_fraction_mass = O2_tuple[1]
        # air_O2_fraction_moles = O2_tuple[2]
        # air_CO2_fraction_mass = CO2_tuple[1]
        # air_Ar_fraction_mass = AR_tuple[1]
        # air_N2_fraction_mass = N2_tuple[1]

        # for fast lookup of gas species indices/factions etc. in the gas object, fastest in hot loops.
        self.i_O2  = int(self.gas.species_index("O2"))
        self.i_CO2 = int(self.gas.species_index("CO2"))
        self.i_H2O = int(self.gas.species_index("H2O"))
        self.i_AR  = int(self.gas.species_index("AR"))
        self.i_N2  = int(self.gas.species_index("N2"))

        # e.g. self.species_index["NO"] is convenient for diagnostics, emissions, output requests, etc.
        # use like idx = self.owner.species_index["O2"]   or Y[self.owner.species_index["O2"]]
        self.species_index = {
            sp: i
            for i, sp in enumerate(self.gas.species_names)
        }

        self.vprint("phase Tmin, Tmax =", self.gas.min_temp, self.gas.max_temp)
        for sp in self.gas.species():
            thermo = sp.thermo
            if hasattr(thermo, "min_temp") and hasattr(thermo, "max_temp"):
                if thermo.max_temp <= 2200:
                    self.vprint(sp.name, thermo.min_temp, thermo.max_temp)

        # use dictionary for gas path conditions oriented by gas path station number
        self.gaspath_conditions = {}

        #  2.1
        self.sys_enable_liquid_water = sys_enable_liquid_water

        # self.ambient_heatpaths = ambient_heatpaths or []
        # for hp in self.ambient_heatpaths:
        #     hp.system = self

        self.ambient = TAmbient(system=self,
                                name='Ambient',
                                station_nr=ambient_station_nr,
                                Altitude=0,
                                Macha=0,
                                dTs=0,
                                Psa=None,
                                Tsa=None,
                                RH=0,
                                ambient_output_species = ambient_output_species
                                )

        # 1.1 WV dictionary for output during iteration (e.g. for control equations)
        self.output_dict = {}
        self.output_units_dict = {}

        self.component_run_list = [self.ambient] # system model component list, always starting with ambient
        self.shaft_list = []

        self.input_points = np.array([], dtype=float)
        # self.points_output_interval = 1

        self.reset_states_and_errors()

        # system performance, in this case a gs turbine
        self.FG = 0.0
        self.FN = 0.0
        self.RD = 0.0
        self.WF = 0.0
        self.PW = 0.0

        self.reset_output()

        self.mode = None
        # 2.1 Codex 2026-11-23 10:39 CET
        self.dp_succeeded = False
        self.error_tolerance = 0.0001 # default error tolerance 0.1%, override if needed in main code

        # error code constants
        self.no_error = 0
        self.no_convergence_error = 1
        self.max_iterations_exceeded_error = 2
        self.false_convergence_error = 3
        self.exception_error = 4

        self.continue_next_OD_point_on_error = True

        # Flags indicating if shaft or power has alreade been printed / added to output DataFrame
        # is set to True base on FN or PW being non-zero, in subsequent points, FN and/or PW will continue to be outputted
        # regardless being 0 for the remainder of the simulation session
        self.output_shaft_power = False
        self.output_shaft_power_total = False
        self.output_thrust = False

        self.Run_count: int = 0

        self.PW_is_zero_tolerance = 10  # W, below this value, PW is considered zero for output purposes
        self.F_is_zero_tolerance = 10   # N, below this value, FN, FD, RD is considered zero for output purposes

    @staticmethod
    def _normalize(comp: dict[str, float],
                tol: float = 1e-12) -> dict[str, float]:
        total = sum(comp.values())

        if abs(total - 1.0) <= tol:
            return comp.copy()

        inv_total = 1.0 / total
        return {sp: val * inv_total for sp, val in comp.items()}

    def vprint(self, *args, **kwargs):
        if self.VERBOSE:
            print(*args, **kwargs)

    def get_error_text(self, error_code):
        if error_code == self.no_convergence_error:
            return 'Not converged'
        elif error_code == self.max_iterations_exceeded_error:
            return 'Max. nr. of iterations exceeded'
        elif error_code == self.false_convergence_error:
            return 'False Krylov convergence'
        elif error_code == self.exception_error:
            return 'Exception error'
        else:
            return ''
        # Do print to console!
        self.VERBOSE = True

    def get_shaft(self, shaft_id):
        for shaft in self.shaft_list:
            if shaft.shaft_id == shaft_id:
                return shaft
        return None  # Return None if no matching object is found

    # find system model component object by name
    def get_comp(self, component_name):
        for comp in self.component_run_list:
            if comp.name == component_name:
                return comp
        return None  # Return None if no matching object is found

    # 2.1 Codex 2026-11-23 13:08 CET
    def resolve_control(self, control, *, component_name):
        if not isinstance(control, str):
            return control

        matches = [
            component
            for component in self.component_run_list
            if component.name == control
        ]

        if not matches:
            raise ValueError(
                f"{component_name!r} references control {control!r}, "
                "which is missing from component_run_list."
            )
        if len(matches) > 1:
            raise ValueError(
                f"{component_name!r} references control {control!r}, "
                "which appears more than once in component_run_list."
            )

        return matches[0]

    def get_component_object_by_name(self, aname):
        return next((obj for obj in self.component_run_list if obj.name == aname), None)

    def get_gaspathcomponent_object_inlet_stationnr(self, astationnr):
        return next((obj for obj in self.component_run_list if (isinstance(obj, TGaspath)) and (obj.station_in == astationnr)), None)

    # states and errors management
    # ****************************
    def reset_states_and_errors(self):
        self.states = np.array([], dtype=float)
        self.errors = np.array([], dtype=float)

        self.states_metadata = []
        self.errors_metadata = []

        for shaft in self.shaft_list:
            shaft.istate = None

    def add_state(self, owner, description, initial_value):
        self.states = np.append(self.states, initial_value)

        self.states_metadata.append({
            "owner": owner,
            "descr": description,
            "initial_value": initial_value
        })

        return len(self.states) - 1

    def add_error(self, owner, description, initial_value):
        self.errors = np.append(self.errors, initial_value)

        self.errors_metadata.append({
            "owner": owner,
            "descr": description
        })

        return len(self.errors) - 1

    def reinit_states_and_errors(self):
        self.states[:] = [
            info["initial_value"] for info in self.states_metadata
        ]
        self.errors[:] = 0.0

    def get_state_info(self, i):
        return {
            **self.states_metadata[i],
            "value": self.states[i]
        }

    def get_error_info(self, i):
        return {
            **self.errors_metadata[i],
            "value": self.errors[i]
        }

    @property
    def states_info(self):
        return [
            f"{info['owner'].name + '.' + info['descr']:<25} {value:9.6g}"
            for info, value in zip(
                self.states_metadata, self.states, strict=True
            )
        ]

    @property
    def errors_info(self):
        return [
            f"{info['owner'].name + '.' + info['descr']:<25} {value:9.6g}"
            for info, value in zip(
                self.errors_metadata, self.errors, strict=True
            )
        ]

    def vprint_states_and_errors_check(self):
        self.vprint(f"Nr. of state variables: {len(self.states)}\nNr. of error equations: {len(self.errors)}")
        if len(self.states) != len(self.errors):
            raise ValueError("number of error equations must equal number of state variables")

    def list_states_and_errors(self):
        """Return aligned Markdown tables of system states and errors."""

        def format_table(title, entries):

            # Extract component and parameter names
            rows = [
                (
                    str(entry["owner"].name).replace("|", r"\|"),
                    str(entry["descr"]).replace("|", r"\|")
                )
                for entry in entries
            ]

            # Determine column widths
            index_width = max(5, len(str(len(rows) - 1)))
            component_width = max(
                9, *(len(component) for component, _ in rows)
            )
            name_width = max(
                4, *(len(name) for _, name in rows)
            )

            # Model-specific title
            title = self.model_name.upper() + " " + title

            # Markdown table header
            lines = [
                f"### {title}",
                f"| {'Index':>{index_width}} | "
                f"{'Component':<{component_width}} | "
                f"{'Name':<{name_width}} |",
                f"|{'-' * (index_width + 1)}:|"
                f"{'-' * (component_width + 2)}|"
                f"{'-' * (name_width + 2)}|",
            ]

            # Table rows
            for i, (component, name) in enumerate(rows):
                lines.append(
                    f"| {i:>{index_width}} | "
                    f"{component:<{component_width}} | "
                    f"{name:<{name_width}} |"
                )

            return "\n".join(lines)

        states_table = format_table("States", self.states_metadata)
        errors_table = format_table("Errors", self.errors_metadata)

        return states_table + "\n\n" + errors_table

    # combined: use debug_errors_states property
    @property
    def debug_states_errors(self):
        """Return aligned states and errors for inspection in the debugger."""

        # nw = 25  # Name column width
        vw = 13  # Value column width
        nws =nwe = 0 # Init column widths to 0, will be set to max width of name and value columns

        for d in self.states_metadata:
            nws = max(nws, len(d["owner"].name)+len(d["descr"])+1)
        for d in self.errors_metadata:
            nwe = max(nwe, len(d["owner"].name)+len(d["descr"])+1)

        return [
            f"{'State':<{nws}} {'Value':>{vw}}   "
            f"{'Error':<{nwe}} {'Residual':>{vw}}",

            f"{'-'*nws} {'-'*vw}   {'-'*nwe} {'-'*vw}",

            *[
                f"{ns['owner'].name + '.' + ns['descr']:<{nws}} "
                f"{vs:{vw}.6g}   "
                f"{ne['owner'].name + '.' + ne['descr']:<{nwe}} "
                f"{ve:{vw}.6g}"
                for ns, vs, ne, ve in zip(
                    self.states_metadata,
                    self.states,
                    self.errors_metadata,
                    self.errors,
                    strict=True,
                )
            ],
        ]

    def reset_output(self):
        self._output_rows = []
        self.output_table = None

    def reinit_system(self):
        for shaft in self.shaft_list:
            shaft.PW_sum = 0
        # global FG, FN, RD, WF
        self.FG = 0.0    # Gross thrust kN
        self.FN = 0.0    # Net thrust kN
        self.RD = 0.0    # Ram drag kN
        self.WF = 0.0    # Total fuel kg/s
        self.PW = 0.0    # Total net output shaft power kW

    def final_output(self, point_time, mode):
        self.output_dict = {}
        self.output_dict['Point/Time'] = point_time
        self.output_dict['Mode'] = mode
        self.output_dict['Description'] = self.descr
        # Run simulation code of all components in the system model
        for comp in self.component_run_list:
            self.output_dict.update(comp.get_outputs())
        self.output_dict.update(self.get_outputs(True))

    # 2.1 Codex 2026-11-23 10:39 CET
    # def define_comp_run_list(self, *component_list):
    #         self.component_run_list = [self.ambient, *component_list]
    def define_comp_run_list(self, *component_list):
        run_list = [self.ambient, *component_list]
        self._validate_station_order(run_list)
        self.component_run_list = run_list

    def _validate_station_order(self, run_list):
        from gspy.core.compressor import TCompressor
        from gspy.core.exhaustnozzle import TExhaustNozzle
        from gspy.core.fan import TFan
        from gspy.core.inlet import TInlet
        from gspy.core.turbine import TTurbine

        producers = {}

        def require(station, consumer):
            if station not in producers:
                raise ValueError(
                    f"Component {consumer.name!r} reads station {station!r} "
                    "before any component calculates / publishes it."
                )

        def publish(station, producer):
            if station in producers:
                raise ValueError(
                    f"Station {station!r} is calculated / published by both "
                    f"{producers[station].name!r} and {producer.name!r}."
                )
            producers[station] = producer

        for comp in run_list:
            if comp is self.ambient:
                publish(comp.station_nr, comp)
                continue

            if not isinstance(comp, TGaspath):
                continue

            if isinstance(comp, TInlet):
                require(self.ambient.station_nr, comp)
                # The inlet creates this station at DP and updates it in place.
                publish(comp.station_in, comp)
            else:
                require(comp.station_in, comp)

            publish(comp.station_out, comp)

            if isinstance(comp, TCompressor):
                for bleed in comp.Bleeds or ():
                    publish(bleed.station_in, comp)
                    publish(bleed.station_out, bleed)

            if isinstance(comp, TTurbine):
                for cooling_flow in comp.CoolingFlows or ():
                    require(cooling_flow.station_in, cooling_flow)
                    publish(cooling_flow.station_out, cooling_flow)

            if isinstance(comp, TFan):
                publish(comp.station_out_duct, comp)

            if isinstance(comp, TExhaustNozzle):
                publish(comp.station_throat, comp)


    # method running component model simulations/calculations
    # from inlet(s) through exhaust(s)
    def Do_Run(self, mode, point_time, states_par):
        if mode == 'DP':
            #  reset OD states and error, DP mode will redefine
            self.reset_states_and_errors()

        # global system_model, states, errors, Ambient, Control
        # states_par may be None (e.g. in DP mode)
        if states_par is not None:
            self.states = states_par.copy()
        self.reinit_system()

        self.output_dict['Point/Time'] = point_time
        self.output_dict['Mode'] = mode
        self.output_dict['Description'] = self.descr

        # 1.6 new PreRun virtual method
        for comp in self.component_run_list:
            comp.PreRun(mode, point_time)

        # 2.1
        for shaft in self.shaft_list:
            shaft.Run(mode, point_time)

        # Run simulation code of all components in the system model
        for comp in self.component_run_list:
            comp.Run(mode, point_time)
            # load comp data into the output_dict
            self.output_dict.update(comp.get_outputs())

        # update again all outputs: in case component properties updated
        # by other components Run code later in the component list (e.g. heatsing Q_balance)
        for comp in self.component_run_list:
            self.output_dict.update(comp.get_outputs())
        # load system performance (self) data into the output_dict
        self.output_dict.update(self.get_outputs(False))

        # note that anything calculated in PostRun will not end up in the output_dict !
        # but can be added explicitly in PostRun implementations
        for comp in self.component_run_list:
            comp.PostRun(mode, point_time)

        self.Run_count += 1

        return self.errors

    def Run_DP_simulation(self, targets = None, *, descr = None):
        # 2.1 Codex 2026-11-23 10:39 CET
        self.dp_succeeded = False
        self.mode = 'DP'
        self.descr = descr
        self.high_gas_fidelity = True
        self.Run_count = 0
        # define output units
        for comp in self.component_run_list:
            self.output_units_dict.update(comp.get_output_units())
        self.output_units_dict.update(self.get_output_units())

        try:
            # Heat sinks add a design-point heat-balance equation.
            if targets is not None:
                targets = list(targets)
            for comp in self.component_run_list:
                if isinstance(comp, THeatsink):
                    if targets is None:
                        targets = []
                    targets.append((comp, "T", comp, "Q_balance", 0, comp.Q_norm_factor))
                    print(f"DP Target Q=0 for {comp.name} (Q_norm = {comp.Q_norm_factor} [W])")

            if not targets:
                self.Do_Run('DP', 0, None)
            else:
                var_values_ref = [
                    getattr(varobj, varattr)
                    for varobj, varattr, *_ in targets
                ]

                def targetresiduals(dp_variables):
                    for i, (varobj, varattr, *_) in enumerate(targets):
                        setattr(varobj, varattr, dp_variables[i] * var_values_ref[i])
                    self.Do_Run('DP', 0, None)

                    residuals = []
                    for _, _, targetobj, targetattr, targetvalue, F_norm in targets:
                        actual = getattr(targetobj, targetattr)
                        residuals.append((actual - targetvalue) / (F_norm or targetvalue))
                    return residuals

                solution = root(
                    targetresiduals,
                    [1.0] * len(targets),
                    method='krylov',
                    options={
                        'maxiter': 100,
                        'fatol': self.error_tolerance,
                        'jac_options': {'rdiff': 1e-4},
                    },
                )

                if not solution.success:
                    raise RuntimeError(f"DP target solve failed: {solution.message}")

                residuals = np.asarray(targetresiduals(solution.x), dtype=float)
                if not np.all(np.isfinite(residuals)):
                    raise RuntimeError("DP target solve produced non-finite residuals")

                max_residual = np.max(np.abs(residuals))
                if max_residual > self.error_tolerance:
                    raise RuntimeError(
                        f"DP target residual {max_residual:g} exceeds "
                        f"tolerance {self.error_tolerance:g}"
                    )

                self.vprint("DP simulation target equations solution:")
                for varobj, varattr, targetobj, targetattr, targetvalue, _ in targets:
                    self.vprint(f"\t{f'{targetobj.name}.{targetattr}':<26} = {targetvalue:>10} (target)   at {f'{varobj.name}.{varattr}':<26} = {f'{getattr(varobj, varattr)}':>22}")

            self.targets = targets
            self.Do_Output('DP', 0, self.no_error)
        except Exception as exc:
            try:
                self.Do_Output('DP', 0, self.exception_error)
            except Exception as output_error:
                exc.add_note(f"Could not report the failed design point: {output_error}")
            raise

        self.dp_succeeded = True

    # 2.1
    def get_value_at_point_time(self, a_point_time):
        if len(self.input_points) == 0:
            raise RuntimeError("Number of input points cannot be 0")
        elif len(self.input_points) == 1:
            return float(self.input_points[0, 1])
        else:
            times = self.input_points[:, 0]
            values = self.input_points[:, 1]
            return float(np.interp(a_point_time, times, values))

    def Run_OD_simulation(self, descr = None, reinit_states_and_errors = True):
        # 2.1 Codex 2026-11-23 10:39 CET
        if not self.dp_succeeded:
            raise RuntimeError(
                "Must run a successful design-point simulation before running off-design."
            )

        def newton_solver(residuals, x0, tol, maxiter,
                        h=1e-5, jacobian_method='forward'):

            x = x0.copy()

            for iteration in range(maxiter + 1):
                f = residuals(x).copy()
                rmax = np.max(np.abs(f))

                if rmax <= tol:
                    return OptimizeResult(
                        x=x,
                        fun=f,
                        success=True,
                        nit=iteration,
                        message="Newton convergence achieved."
                    )

                if iteration == maxiter:
                    break

                n = len(x)
                J = np.zeros((len(f), n))

                for i in range(n):

                    if jacobian_method in ('forward', 'central'):
                        xp = x.copy()
                        xp[i] += h
                        fp = residuals(xp).copy()

                    if jacobian_method in ('backward', 'central'):
                        xm = x.copy()
                        xm[i] -= h
                        fm = residuals(xm).copy()

                    if jacobian_method == 'forward':
                        J[:, i] = (fp - f) / h

                    elif jacobian_method == 'backward':
                        J[:, i] = (f - fm) / h

                    elif jacobian_method == 'central':
                        J[:, i] = (fp - fm) / (2 * h)

                    else:
                        raise ValueError("Invalid Jacobian method.")

                dx = np.linalg.solve(J, -f)
                x += dx

            return OptimizeResult(
                x=x,
                fun=f,
                success=False,
                nit=iteration,
                message="Maximum Newton iterations reached."
            )

        def residuals(states):
            # residuals will return residuals of system conservation equations, schedules, limiters etc.
            # the residuals are the errors returned by Do_Run
            # 2.1
            # errors = self.Do_Run('OD', point_time, states)
            # return errors
            # Return an independent residual vector to the numerical solver (copy of the errors array) to avoid overwriting the internal state of the system model.:

            #  ?
            return self.Do_Run('OD', point_time, states).copy()
            # e = self.Do_Run('OD', point_time, states)
            # e = self.Do_Run('OD', point_time, states).copy()
            # return e

        # 2.1 Codex 2026-11-23 22:09 CET
        # if self.states.size != len(self.state_names):
        #     raise RuntimeError("OD state values and names have different counts.")
        # if self.errors.size != len(self.error_names):
        #     raise RuntimeError("OD residual values and names have different counts.")
        if self.states.size != self.errors.size:
            raise RuntimeError(
                f"OD solve has {self.states.size} states and "
                f"{self.errors.size} residuals. The root solver requires equal counts."
            )

        #  2.1
        self.mode = 'OD'
        self.descr = descr

        try:
            # start with all states 1 and errors 0
            self.vprint_states_and_errors_check()
            if reinit_states_and_errors:
                self.reinit_states_and_errors()
            maxiter=100
            successcount = 0
            failedcount = 0
            for point_time, value in self.input_points:
                # solution returns the residual errors after conversion (shoudl be within the tolerance 'tol')
                self.Run_count = 0
                rmax = 0

                try:
                    def find_solution(high_gas_fidelity):
                        nonlocal rmax, solution
                        rmax = 0.0
                        solution = None

                        self.high_gas_fidelity = high_gas_fidelity

                        # solution = root(residuals,
                        #                 #  ????
                        #                 # self.states,
                        #                 self.states.copy(),
                        #                 method = 'krylov',
                        #                 # tol=self.error_tolerance,
                        #                 # options={'maxiter': maxiter})
                        #                     options={
                        #                             'maxiter': maxiter,
                        #                             'fatol': self.error_tolerance,     # absolute residual target
                        #                             #  slowing things down:
                        #                             # 'xatol': 1e-12,                  # avoid premature "small step" success
                        #                             # note that at the initial pass of residuals, we get a warning:
                        #                             # "invalid value encountered in scalar divide", which is benign
                        #                             'line_search': None,
                        #                             'jac_options' :{
                        #                                 # 'rdiff': 1e-4,   # larger relative perturbation step
                        #                                 'rdiff': 1e-4,
                        #                                 'method': 'gmres',
                        #                                 }
                        #                             }
                        # )

                        # solution = root(
                        #     residuals,
                        #     self.states.copy(),
                        #     method='hybr',
                        #     options={
                        #         'maxfev': 500,
                        #         'xtol': 1e-8,
                        #         'eps': 1e-8,
                        #     }
                        #                 )

                        solution = newton_solver(
                            residuals,
                            self.states,
                            tol=self.error_tolerance,
                            maxiter=maxiter
                        )

                        return solution

                        # r = residuals(solution.x)
                        # rmax = np.max(np.abs(r))
                        # if rmax > self.error_tolerance:
                        #     raise RuntimeError(f"{self.get_error_text(self.false_convergence_error)}: residual {rmax}, high_gas_fidelity {high_gas_fidelity}")
                        # return solution

                    # iterate towards solution without time consuming calculations (e.g. Cantera chemical equilibrium)
                    solution = find_solution(high_gas_fidelity = False)
                    if solution.success:
                        # now iterate to precise high gas fidelity solution
                        # ????
                        # self.states = solution.x
                        self.states[:] = solution.x
                        solution = find_solution(high_gas_fidelity = True)

                    self.Do_Output('OD', point_time, self.no_error if solution.success else self.no_convergence_error)

                    if solution.success:
                        successcount = successcount + 1
                    else:
                        failedcount = failedcount + 1
                        print(f"Could not find a solution for point {point_time} with max {maxiter} iterations")

                except Exception as e:
                    if rmax > self.error_tolerance:
                        error_index = self.false_convergence_error
                    else:
                        error_index = self.exception_error

                    self.Do_Output('OD', point_time, error_index)
                    failedcount += 1

                    print(f"OD simulation: Error at point {point_time}: {e}")

                    if solution is not None:
                        print("Success:", solution.success)
                        print("Message:", solution.message)
                        print("Solver residual:", np.max(np.abs(solution.fun)))

                    print("GSPy residual:", np.max(np.abs(self.errors)))

                    if not self.continue_next_OD_point_on_error:
                        break

        except Exception as e:
            self.Do_Output('OD', point_time, self.exception_error)
            failedcount = failedcount + 1
            print(f"OD simulation: exception error: {e}")

        self.vprint(f"{successcount} OD points calculated, {failedcount} failed")

        # v1.2 return number of succesfully calculated points
        return successcount

    def PrintPerformance(self, mode, point_time, is_final_output = False):
        print(f"System performance ({mode}) Point/Time:{point_time}")
        print(f"\tFuel flow : {self.WF:.2f} kg/s")
        if is_final_output and (not math.isclose(self.FG, 0.0, abs_tol=self.F_is_zero_tolerance)) or (not math.isclose(self.RD, 0.0, abs_tol=self.F_is_zero_tolerance)) or self.output_thrust:
            self.output_thrust = True
            self.FN = self.FG - self.RD
            print(f"\tGross thrust: {self.FG:.2f} kN")
            print(f"\tRam drag    : {self.RD:.2f} kN")
            print(f"\tNet thrust  : {self.FN:.2f} kN")
            print(f"\tTSFC        : {self.WF / self.FN * 1000 if self.FN != 0 else float('nan')}")
        self.PW = 0
        for shaft in self.shaft_list:
            self.PW += shaft.PW_sum
            print(f"\tPower offtake shaft {shaft.shaft_id} : {shaft.PW_sum/1000:.2f} kW")
        for component in self.component_run_list:
            if isinstance(component, TShaftComponent):
                self.PW -= component.get_drive_shaft_power(self.mode)
        if is_final_output and (not math.isclose(self.PW, 0.0, abs_tol=self.PW_is_zero_tolerance)) or self.output_shaft_power_total: # ignoring PW <= 10 W
            self.output_shaft_power_total = True
            print(f"\tTotal power output : {self.PW/1000:.3f} kW")
            print(f"\tSFC shaft power    : {self.WF / self.PW  * 1e6:.3f} g/s/kW" if self.PW != 0 else f"{float('nan')}")

    # 2.0.0.0
    def get_outputs(self, is_final_output = False):
        out = {}
        out["WF"] = self.WF
        if (not math.isclose(self.FG, 0.0, abs_tol=self.F_is_zero_tolerance)) or (not math.isclose(self.RD, 0.0, abs_tol=self.F_is_zero_tolerance)) or self.output_thrust:
            # flag to indicate thrust has been added to output for subsequent points
            self.output_thrust = True
            self.FN = self.FG - self.RD
            out["FG"] = self.FG
            out["FN"] = self.FN
            out["RD"] = self.RD
            out["TSFC"] = self.WF / self.FN * 1000 if self.FN != 0 else float("nan")
        self.PW = 0
        for shaft in self.shaft_list:
            self.PW += shaft.PW_sum
            if (not math.isclose(shaft.PW_sum, 0.0, abs_tol=self.PW_is_zero_tolerance)) or self.output_shaft_power: # ignoring PW <= 10 W
                # flag to indicate thrust has been added to output for subsequent points
                self.output_shaft_power = True
                out[f"PW{shaft.shaft_id}"] = shaft.PW_sum/1000
        for component in self.component_run_list:
            if isinstance(component, TShaftComponent):
                self.PW -= component.get_drive_shaft_power(self.mode)
        if is_final_output and (not math.isclose(self.PW, 0.0, abs_tol=self.PW_is_zero_tolerance)) or self.output_shaft_power_total: # ignoring PW <= 10 W
            self.output_shaft_power_total = True
            out["PW"] = self.PW/1000
            if is_final_output and (not math.isclose(self.PW, 0.0, abs_tol=self.PW_is_zero_tolerance)):
                out["SFCshaft"] = self.WF / self.PW * 1e6 # g/s/kW

        out["Run_count"] = str(self.Run_count)
        return out

    def get_output_units(self):
        units = {}
        units["WF"] = "[kg/s]"
        units["FG"] = "[kN]"
        units["FN"] = "[kN]"
        units["RD"] = "[kN]"
        units["TSFC"] = "[g/s/kN]"
        for shaft in self.shaft_list:
            units[f"PW{shaft.shaft_id}"] = "[kW]"
        units["PW"] = "[kW]"
        units["SFCshaft"] = "[g/s/kW]"
        return units

    def print_DP_equation_solution(self):
        if self.targets != None:
            self.vprint(f"DP simulation equations solution:")
            for i, (varobj, varattr, targetobj, targetattr, targetvalue, F_norm) in enumerate(self.targets):
                self.vprint(f"\t{f'{targetobj.name}.{targetattr}':<26} = {targetvalue:>10} (target)   at {f'{varobj.name}.{varattr}':<26} = {f'{getattr(varobj, varattr)}':>22}")

    def Do_Output(self, mode, point_time, error_code):

        # re-generate output_dict based on converged or iteration end model status
        self.final_output(point_time, mode)

        # output to terminal
        if self.VERBOSE:
            # 1.4
            print(f"")
            print(f"Point {point_time}:")

            for comp in self.component_run_list:
                comp.PrintPerformance(self.mode, point_time)
            self.PrintPerformance(self.mode, point_time, True)

        #  2.0
        self.output_dict['Comment'] = self.get_error_text(error_code)

        #  2.0
        # add output of this point (ouptut_dict) to output_rows dictionary
        self._output_rows.append(self.output_dict.copy())

        # 2.1 keep track of last point_time value
        self.point_time = point_time

    def prepare_output_table(self):
        #  collect output_rows in dataframe, for processing in OutputToCSV, Plot_X_nY_graph, PlotMaps etc.
        if self.output_table is None:
            self.output_table = pd.DataFrame(self._output_rows)

    # def AddOutputBreak(self, break_mode = "<br>", break_comment = ""):
    def AddOutputBreak(self, break_mode = OUTPUT_BREAK_ROW, break_comment = ""):
        break_row = {
            col: np.nan
            for col in self.output_dict.keys()
        }

        break_row["Mode"] = break_mode
        break_row["Comment"] = break_comment

        self._output_rows.append(break_row)

    def AddOutputGroupBreak(self, break_mode = "<grbr>", break_comment = ""):
        self.AddOutputBreak(break_mode = break_mode, break_comment = break_comment)

    # def OutputToCSV(self):
    #     # Export to Excel
    #     os.makedirs(self.output_dir_path, exist_ok=True)
    #     outputcsvfilename = os.path.join(self.output_dir_path, self.model_name + ".csv")
    #     self.prepare_output_table()
    #     self.output_table.to_csv(outputcsvfilename, index=False, float_format='%.6f')
    #     self.vprint("output saved in "+outputcsvfilename)

    def OutputToCSV(self):
        # 2.1 Already done at design point
        # # define output units
        # for comp in self.component_run_list:
        #     self.output_units_dict.update(comp.get_output_units())
        # self.output_units_dict.update(self.get_output_units())

        os.makedirs(self.output_dir_path, exist_ok=True)
        outputcsvfilename = os.path.join(
            self.output_dir_path,
            self.model_name + ".csv"
        )

        self.prepare_output_table()

        with open(outputcsvfilename, "w", newline="") as f:
            # Header
            f.write(",".join(self.output_table.columns) + "\n")

            # Units
            f.write(",".join(
                self.output_units_dict.get(col, "")
                for col in self.output_table.columns
            ) + "\n")

            # Data
            self.output_table.to_csv(
                f,
                index=False,
                header=False,
                float_format="%.6f"
            )

        self.vprint("output saved in " + outputcsvfilename)

    def Plot_X_nY_graph(
            self,
            title,
            filename_suffix,
            xcol,
            ycollist,
            do_show=False,
            exclude_errors=True):

        self.prepare_output_table()

        # Create n subplots stacked vertically, sharing the same X-axis.
        fig, axes = plt.subplots(
            nrows=len(ycollist),
            ncols=1,
            sharex=True,
            figsize=(8, 10)
        )

        axes = np.atleast_1d(axes)

        for ax in axes:
            ax.grid(
                True,
                linestyle=':',
                linewidth=1.0,
                alpha=1.0
            )

        xname, xlabel = xcol

        # Normalize Mode once for consistent comparisons.
        modes = (
            self.output_table["Mode"]
            .astype(str)
            .str.strip()
            .str.upper()
        )

        # Rows to skip when drawing: Comment contains "Exception error".
        if exclude_errors and "Comment" in self.output_table.columns:
            error_rows = (
                self.output_table["Comment"]
                .astype(str)
                .str.contains("Exception error", regex=False)
            )
        else:
            error_rows = pd.Series(False, index=self.output_table.index)

        # dp_mask = modes.eq("DP")
        dp_mask = modes.eq("DP") & ~error_rows

        # Split output into datasets using break rows added by AddOutputBreak().
        # break_rows = modes.eq("<BR>") Because of case sensitivity in filter/search options (.str.upper()), use upper() to normalize
        break_rows = modes.eq(OUTPUT_BREAK_ROW.upper())
        dataset_id = break_rows.cumsum()

        operating_datasets = []

        for _, dataset in self.output_table.loc[~break_rows].groupby(
                dataset_id[~break_rows],
                sort=False):

            dataset_modes = (
                dataset["Mode"]
                .astype(str)
                .str.strip()
                .str.upper()
            )

            # od_dataset = dataset.loc[dataset_modes.eq("OD")]
            od_dataset = dataset.loc[
                dataset_modes.eq("OD") & ~error_rows.loc[dataset.index]
            ]

            if not od_dataset.empty:
                description = (
                    od_dataset["Description"]
                    .dropna()
                    .astype(str)
                )

                run_name = (
                    description.iloc[0].split(",", 1)[0].strip()
                    if not description.empty
                    else f"OD run {len(operating_datasets) + 1}"
                )

                # Retain the first source-row index for legend sorting.
                source_index = od_dataset.index[0]

                operating_datasets.append(
                    (source_index, od_dataset, run_name)
                )

        colors = (
            plt.rcParams["axes.prop_cycle"]
            .by_key()
            .get("color", ["navy"])
        )

        # Legend entries stored as:
        # (first source-row index, Matplotlib handle, legend label)
        legend_entries = []

        for yaxisnr, item in enumerate(ycollist):
            col = item[0]
            label = item[1] if len(item) > 1 else item[0]
            default_color = item[2] if len(item) > 2 else None

            ax = axes[yaxisnr]

            # Plot every break-separated OD run using a different color.
            for dataset_index, (
                    source_index,
                    dataset,
                    run_name) in enumerate(operating_datasets):

                color = (
                    default_color
                    if (
                        len(operating_datasets) == 1
                        and default_color is not None
                    )
                    else colors[dataset_index % len(colors)]
                )

                line, = ax.plot(
                    dataset[xname],
                    dataset[col],
                    color=color,
                    zorder=2
                )

                # Legend entries are only required for the first subplot.
                if yaxisnr == 0:
                    legend_entries.append(
                        (source_index, line, run_name)
                    )

            ax.set_ylabel(label)

            # Plot design points.
            design_point_handle = ax.scatter(
                self.output_table.loc[dp_mask, xname],
                self.output_table.loc[dp_mask, col],
                s=40,
                marker="s",
                facecolors="yellow",
                edgecolors="black",
                linewidths=0.8,
                zorder=3
            )

            # Add the design-point legend entry at the position of the first
            # design-point row in output_table.
            if yaxisnr == 0 and dp_mask.any():
                first_dp_index = self.output_table.index[dp_mask][0]

                legend_entries.append(
                    (
                        first_dp_index,
                        design_point_handle,
                        "Design point"
                    )
                )

        axes[-1].set_xlabel(xlabel)

        # Sort legend items according to their first occurrence in output_table.
        legend_entries.sort(key=lambda entry: entry[0])

        if legend_entries:
            legend_handles = [
                entry[1]
                for entry in legend_entries
            ]

            legend_labels = [
                entry[2]
                for entry in legend_entries
            ]

            axes[0].legend(
                legend_handles,
                legend_labels,
                loc="best"
            )

        fig.suptitle(title, fontsize=14)
        fig.tight_layout(rect=[0, 0, 1, 0.96])

        if do_show:
            plt.show()

        jpg_filename = os.path.join(
            self.output_dir_path,
            self.model_name + filename_suffix + ".jpg"
        )

        fig.savefig(jpg_filename)

        self.vprint(
            "x-4y plot saved in " + jpg_filename
        )

    def PlotMaps(self, prefix="", suffix=""):
        self.prepare_output_table()

        for comp in self.component_run_list:
            comp.PlotMaps(prefix=prefix, suffix=suffix)