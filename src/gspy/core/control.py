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

import numpy as np
from gspy.core.base_component import TComponent
from gspy.core.utils import format_value

class TControl(TComponent):
    def __init__(self,
                 *,
                 DP_input_value,
                 OD_start_value,
                 OD_end_value = None,
                 OD_point_step_value = None,
                 OD_controlled_parameter_name=None,
                 OD_controlled_parameter_norm_factor = None,
                 point_time_value_array = None,
                #   3.0
                 active = True,
                 **kwargs):
        # note that, if OD_controlledparname != None:
        #    OD_startvalue, OD_endvalue, OD_pointstepvalue represent the values of the OD_controlledparname
        # else:
        #    they are the direct input values of the component using this control (like fuel flow for a combustor for example)
        # DP_inputvalue always is direct input values of the component using this control
        super().__init__(**kwargs) # no control controlling a control (yet)
        # 2.1
        self.re_init_input(map_filename = self.map_filename,
                    DP_input_value = DP_input_value,
                    OD_start_value = OD_start_value,
                    OD_end_value = OD_end_value,
                    OD_point_step_value = OD_point_step_value,
                    OD_controlled_parameter_name = OD_controlled_parameter_name,
                    OD_controlled_parameter_norm_factor = OD_controlled_parameter_norm_factor,
                    point_time_value_array = point_time_value_array,
                    #   3.0
                     active = active)
        self._decimal_format = 2 # default decimal format for output table values of this control

    # 2.1
    def re_init_input(self,
                        *,
                        map_filename = None,
                        DP_input_value = None,
                        OD_start_value = None,
                        OD_end_value = None,
                        OD_point_step_value = None,
                        OD_controlled_parameter_name = None,
                        OD_controlled_parameter_norm_factor = None,
                        # point_time_value_array:
                        #   - either an array with control demand/input values
                        #     (point_time incremented automaticall from OD_start_value)
                        #   - or an array with [point_time, value] pairs, like
                        #       point_values = np.array([
                        #                     [3.0, 11],
                        #                     [4.5, 10],
                        #                     [5.0, 9]
                        #                 ])
                        point_time_value_array = None,
                        active = True):
        self.map_filename = map_filename # for use in customized child classes, e.g. with lookup tables
        if DP_input_value is not None:
            self.DP_input_value = DP_input_value
        if OD_start_value is None:
            self.OD_start_value = self.system.point_time + 1
        else:
            self.OD_start_value = OD_start_value
        self.OD_end_value = OD_end_value
        self.OD_point_step_value = OD_point_step_value
        self.OD_controlled_parameter_name = OD_controlled_parameter_name
        self.OD_controlled_parameter_norm_factor = OD_controlled_parameter_norm_factor
        self.control_parameter_demand = None
        # if point_time_value_array is not None:
        #     self.point_time_value_array = np.asarray(point_time_value_array)
        # self.point_time_value_array = (
        #     None if point_time_value_array is None
        #     else np.asarray(point_time_value_array)
        if point_time_value_array is None:
            self.point_time_value_array = None
        else:
            arr = np.asarray(point_time_value_array, dtype=float)
            if arr.ndim == 1:
                # Input is only values: [1.2, 1.8, 2.5]
                values = arr
                point_times = self.OD_start_value + np.arange(len(values), dtype=float)

                return np.column_stack((point_times, values))

            elif arr.ndim == 2 and arr.shape[1] == 2:
                # Input is already [[time, value], ...]
                return arr

            else:
                raise ValueError("input_points must be either [values...] or [[time, value], ...]")

        if not ((OD_point_step_value == None) and (OD_end_value == None)): # single point input
            if (abs(OD_point_step_value) == 0) or ((OD_end_value - OD_start_value) * OD_point_step_value < 0):
                raise Exception("Invalid control variable begin, end and step values")

        # 3.0
        self.active = active

        return self.get_OD_input_points()

    def set_input_normalization_factor(self, norm_factor):
        self.DP_input_value = norm_factor

    # 2.1
    # def get_OD_input_points(self):
    def get_OD_input_points(self, start_point_time = 0):
        if self.point_time_value_array is not None:
            # point_time array with values already given in point_time_value_array
            return self.point_time_value_array
        else:
            # make a simple point_time values array using start, end and step size
            if (self.OD_end_value == None) or (self.OD_point_step_value == None):
                point_count = 1
            else:
                point_count = round(abs((self.OD_end_value - self.OD_start_value) / self.OD_point_step_value) + 1)

            self.start_point_time = start_point_time
            # default is using self.OD_start_value, self.OD_end_value, self.OD_point_step_value
            # to make a constant step size series of inputs
            point_times = start_point_time + np.arange(point_count)
            if self.OD_point_step_value is None:
                values = self.OD_start_value
            else:
                values = self.OD_start_value + np.arange(point_count) * self.OD_point_step_value

            # self.OD_input_points = np.arange(0, point_count, 1)
            self.OD_input_points = np.column_stack((point_times, values))
            # return np.arange(0, point_count, 1)
            return self.OD_input_points

    def get_OD_input_value_at_point_time(self, a_point_time):
        if len(self.OD_input_points) == 0:
            raise RuntimeError("Number of input points cannot be 0")
        elif len(self.OD_input_points) == 1:
            return float(self.OD_input_points[0, 1])
        else:
            times = self.OD_input_points[:, 0]
            values = self.OD_input_points[:, 1]
            return float(np.interp(a_point_time, times, values))

    def Run(self, mode, point_time):
        if mode == 'DP':
            # in case of DP control
            self.input_value = self.DP_input_value
        elif self.active:
            # 3.0 WV must be able to have more that one control series, keep separate (not via system)
            # point_time_input_value = self.system.get_value_at_point_time(point_time)
            point_time_input_value = self.get_OD_input_value_at_point_time(point_time)
            if self.OD_controlled_parameter_name == None:
                # just simple open loop control
                # 2.0 OK Allow single value input of OD_start_value only
                # self.input_value = self.OD_start_value + self.OD_input_points[point_time] * self.OD_point_step_value
                self.input_value = self.OD_start_value # basic value
                if not((self.OD_end_value == None) or (self.OD_point_step_value == None)):
                    # 2.1
                    # self.input_value = self.input_value + self.OD_input_points[point_time] * self.OD_point_step_value
                    self.input_value = point_time_input_value
            else:
                # input is coming from state, iterating toward value satisfying control equation
                self.input_value = self.DP_input_value * self.system.states[self.istate_control]
            # 2.0 OK Allow single value input of OD_start_value only
            # self.control_parameter_demand = self.OD_start_value + self.OD_input_points[point_time] * self.OD_point_step_value
            # self.control_parameter_demand = self.OD_start_value

            # Set description of the control for output table
            # 2.1 if (self.system.descr is None) and (self.OD_controlled_parameter_name is not None):
            # Update the Description if there is no description yet or if the control is controlling a parameter (OD_controlled_parameter_name is not None)
            if (self.system.descr is None) or ("Control: " + self.name + ", " in self.system.descr):
                # create a message for the output table, describing the control and its input value
                if  (self.OD_controlled_parameter_name is not None):
                    # self.system.descr = "Control: " + self.name + ", " + str(self.OD_controlled_parameter_name) + " = " + format_value(point_time_input_value, decimals=self.decimal_format)
                    unit = self.owner.output_units_dict.get(self.OD_controlled_parameter_name, "")
                    separator = "" if not unit or unit in ("[°]", "[′]", "[″]") else " "
                    self.system.descr = (
                        f"Control: {self.name}, {self.OD_controlled_parameter_name} = "
                        f"{format_value(point_time_input_value, decimals=self.decimal_format)}"
                        f"{separator}{unit}"
                    ).strip()
                else:
                    # self.system.descr = "Control: " + self.name + ", input = " + format_value(point_time_input_value, decimals=self.decimal_format)
                    self.system.descr = (
                        f"Control: {self.name}, input = "
                        f"{format_value(point_time_input_value, decimals=self.decimal_format)}"
                    )

            # # if not((self.OD_end_value == None) or (self.OD_point_step_value == None)):
            #     #  2.1
            #     # self.control_parameter_demand = self.control_parameter_demand + self.OD_input_points[point_time] * self.OD_point_step_value
            # self.control_parameter_demand = point_time_input_value
            # self.control_parameter_demand = self.system.get_value_at_point_time(point_time)
            self.control_parameter_demand = self.get_OD_input_value_at_point_time(point_time)
        else:
            # control not active
            pass
        pass

    # 1.1 WV PostRun evaluates the equation for controlling parameter named OD_controlledparName to input
    # note that anything calculated in PostRun will not end up in the output_dict !
    def PostRun(self, mode, point_time):
        # super().PostRun(mode, point_time)
        if self.OD_controlled_parameter_name is not None:
            if mode == 'DP':
                # self.system.states = np.append(self.system.states, 1)
                # self.istate_control = self.system.states.size-1
                self.istate_control = self.system.add_state(self, 'Control_state', 1.0)
                # self.system.errors = np.append(self.system.errors, 0)
                # self.ierror_control = self.system.errors.size-1
                self.ierror_control = self.system.add_error(self, 'Control_error', 0.0)
                #  get control parameter DP value
                self.DP_control_parameter_value = self.system.output_dict[self.OD_controlled_parameter_name]
                if self.OD_controlled_parameter_norm_factor is None:
                    self.OD_parameter_norm_factor = self.DP_control_parameter_value
                else:
                    self.OD_parameter_norm_factor = self.OD_controlled_parameter_norm_factor
            else:
                # get control demanded (set point) parameter value from input
                # self.controlpar_demand = self.OD_startvalue + self.OD_inputpoints[point_time] * self.OD_pointstepvalue
                #  get control parameter current value
                # lastrownumber = len(self.owner.OutputTable)
                control_parameter_value = self.system.output_dict[self.OD_controlled_parameter_name]
                self.system.errors[self.ierror_control] = (self.control_parameter_demand - control_parameter_value) / self.OD_parameter_norm_factor
            pass

    # 2.0.0.0
    def get_outputs(self):
        out = super().get_outputs()
        if self.system.mode == 'DP':
            out[self.name+"_setpoint"] = None
            out[self.name+"_input"] = None
        else:
            out[self.name+"_setpoint"] = self.control_parameter_demand
            out[self.name+"_input"] = self.input_value
        return out

    @property
    def decimal_format(self):
        return self._decimal_format

    @decimal_format.setter
    def decimal_format(self, value):
        self._decimal_format = value