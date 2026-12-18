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
#   Oscar Kogenhop

import numpy as np
from gspy.core.turbomap import TTurboMap
#  WV 16-12-2026
from matplotlib.text import Text
from scipy.interpolate import PchipInterpolator

class TCompressorMap(TTurboMap):
    def __init__(self, host_component, name, MapFileName, OL_xcol, OL_Ycol, ShaftString, Ncmapdes, Betamapdes):
        super().__init__(host_component, name, MapFileName, OL_xcol, OL_Ycol, ShaftString, Ncmapdes, Betamapdes)

    def GetSlWcValues(self):
        return self.sl_wc_array

    def GetSlPrValues(self):
        return self.sl_pr_array

    def ReadMap(self, filename):
        super().ReadMap(filename)
        self.nc_values, self.beta_values, self.wc_array = self.ReadNcBetaCrossTable(self.map_file, 'MASS FLOW')
        self.nc_values, self.beta_values, self.eta_array = self.ReadNcBetaCrossTable(self.map_file, 'EFFICIENCY')
        self.nc_values, self.beta_values, self.pr_array = self.ReadNcBetaCrossTable(self.map_file, 'PRESSURE RATIO')
        dummy_value, self.sl_wc_array, self.sl_pr_array = self.ReadNcBetaCrossTable(self.map_file, 'SURGE LINE')
        self.DefineInterpolationFunctions()
        #  16-12-2026
        self.stall_line = PchipInterpolator(
                                            self.sl_wc_array,
                                            self.sl_pr_array[0],
                                            extrapolate=True
                                        )

    #  WV 16-12-2026
    def SurgeMargin(self, Wc, PR):
        """Return pressure-ratio-based surge margin in percent. PR at the same Wc"""
        PR_map = PR/(self.SF_pr_deter + 1)/(self.SFmap_PR) + 1
        Wc_map = Wc/self.SF_wc_deter/self.SFmap_Wc
        PR_stall = self.stall_line(Wc_map)
        return 100.0 * (PR_stall / PR_map - 1.0)


    def PlotMap(self, use_scaled_map = True, do_plot_design_point = True, do_plot_series = True, nc_labels_use_scaling = True, beta_lines = True, beta_label_side = 'end', *, prefix="", suffix=""):
        super().PlotMap(use_scaled_map, do_plot_design_point, do_plot_series, nc_labels_use_scaling, prefix=prefix, suffix=suffix)

        if use_scaled_map:
            self.compSlWcArrayValues = self.sl_wc_array * self.SFmap_Wc
            # must scale around PR = 1
            # self.compSlPRArrayValues = self.sl_pr_array * self.SFmap_PR
            self.compSlPRArrayValues = (self.sl_pr_array - 1) * self.SFmap_PR + 1
        else:
            self.compSlWcArrayValues = self.sl_wc_array
            self.compSlPRArrayValues = self.sl_pr_array

        # Plot Wc-PR top subplot
        for index, NcValue in enumerate(self.NcArrayValues):
            x = self.WcArrayValues[index]
            y = self.PRArrayValues[index]
            self.main_plot_axis.plot(x, y, linewidth=0.25, linestyle='dashed', color='black', label=str(NcValue))
            # Add NcValue text at the last point of the curve
            ymin, ymax = self.main_plot_axis.get_ylim()
            # self.main_plot_axis.text(x[-1], y[-1], f'{NcValue:.1f}', fontsize=8, ha='left', va='center')
            # 1.6.0.6
            # if index == 0:
            #     text_label = f'Nc = {NcValue:.1f}'
            # else:
            #     text_label = f'{NcValue:.1f}'
            label_txt = self._format_nc_label(self._get_nc_label_value(NcValue, self.SFmap_Nc, nc_labels_use_scaling), with_prefix=(index == 0))
            self.main_plot_axis.text(
            # 1.6.0.6
                # x[0], y[0], text_label,
                x[0], y[0], label_txt,
                fontsize=8, ha='left', va='center'
            )
        if beta_lines:
            self._plot_beta_lines(self.main_plot_axis, self.WcArrayValues, self.PRArrayValues, beta_label_side=beta_label_side)

        self.main_plot_axis.set_xlabel('Corected massflow')
        self.main_plot_axis.set_ylabel('Pressure Ratio')

        # Plot surge line
        self.main_plot_axis.plot(self.compSlWcArrayValues, self.compSlPRArrayValues[0], linewidth=1.0, linestyle='solid', color='red', label='Surge Line')
        # self.ax.legend()

        # Contours
        self.main_plot_axis.contourf(self.WcArrayValues,self.PRArrayValues,self.EtaArrayValues, 14 , cmap='RdYlGn', alpha=0.3)
        CS = self.main_plot_axis.contour(self.WcArrayValues,self.PRArrayValues,self.EtaArrayValues,10,colors='slategrey',alpha=0.3,levels = np.linspace(0.64, 0.84, 11))
        self.main_plot_axis.clabel(CS, fontsize=7, inline=True)

        # Break-separated operating datasets
        if do_plot_design_point or do_plot_series:
            self._plot_operating_datasets(
                self.main_plot_axis,
                lambda data: data[self.Wc_in_param].to_numpy(),
                lambda data: data[self.PR_comp_param].to_numpy(),
                include_design_point=do_plot_design_point,
                include_off_design=do_plot_series)

        #  WV 16-12-2026
        for text in self.map_figure.findobj(match=Text):
            text.set_fontsize(text.get_fontsize() * self.font_scale)
        self.map_figure.tight_layout()

        self.map_figure.savefig(self.get_map_figure_file_path(prefix, suffix))

    def PlotDualMap(self, eta_name = 'Eta_is_', use_scaled_map = True, do_plot_design_point = True, do_plot_series = True, nc_labels_use_scaling = True, beta_lines = True, beta_label_side = 'end', *, prefix="", suffix=""):
        super().PlotDualMap(eta_name, use_scaled_map, do_plot_design_point, do_plot_series, nc_labels_use_scaling, prefix=prefix, suffix=suffix)

        # Plot Wc-Eta top subplot
        for index, NcValue in enumerate(self.NcArrayValues):
            self.main_plot_axis.plot(self.WcArrayValues[index], self.EtaArrayValues[index], linewidth=0.25, linestyle='dashed', color='black', label=str(round(NcValue)))
            # 1.6.0.1 self.main_plot_axis.text(8, np.sin(8), "sin(x)", fontsize=12, color="blue")
            # 1.6.0.4
            x = np.asarray(self.WcArrayValues[index])
            y = np.asarray(self.EtaArrayValues[index])
            # First line gets "Nc=\n<value>", others just "<value>"
            label_txt = self._format_nc_label(self._get_nc_label_value(NcValue, self.SFmap_Nc, nc_labels_use_scaling), with_prefix=(index == 0))

            # Optional: stagger vertical offset a bit to reduce collisions when ends align
            dy = (index % 2) * 6 - 3  # -3, +3, -3, +3...
            self._annotate_line_end(
                self.main_plot_axis, x, y,
                label_txt, which="first", color="black", dx=4, dy=dy, fontsize=7
            )

        if beta_lines:
            self._plot_beta_lines(self.main_plot_axis, self.WcArrayValues, self.EtaArrayValues, beta_label_side=beta_label_side)

        self.main_plot_axis.set_ylabel('Efficiency')
        # self.main_plot_axis.set_xlabel('Pressure Ratio')

        # Plot Pr-Eta bottom subplot
        for index, NcValue in enumerate(self.NcArrayValues):
            self.secondary_plot_axis.plot(self.WcArrayValues[index], self.PRArrayValues[index], linewidth=0.25, linestyle='dashed', color='black', label=str(round(NcValue)))
            # 1.6.0.4
            x = np.asarray(self.WcArrayValues[index])
            y = np.asarray(self.PRArrayValues[index])
            label_txt = self._format_nc_label(self._get_nc_label_value(NcValue, self.SFmap_Nc, nc_labels_use_scaling), with_prefix=(index == 0))
            dy = (index % 2) * 6 - 3
            self._annotate_line_end(
                self.secondary_plot_axis, x, y,
                label_txt, which="first", color="black", dx=4, dy=dy, fontsize=7
            )

        if beta_lines:
            self._plot_beta_lines(self.secondary_plot_axis, self.WcArrayValues, self.PRArrayValues, beta_label_side=beta_label_side)

        self.secondary_plot_axis.set_ylabel('Pressure Ratio')
        self.secondary_plot_axis.set_xlabel('Corrected Mass Flow')

        # Break-separated operating datasets
        if do_plot_design_point or do_plot_series:
            self._plot_operating_datasets(
                self.main_plot_axis,
                lambda data: data[self.Wc_in_param].to_numpy(),
                lambda data: data[eta_name + str(self.host_component.name)].to_numpy(),
                include_design_point=do_plot_design_point,
                include_off_design=do_plot_series)
            self._plot_operating_datasets(
                self.secondary_plot_axis,
                lambda data: data[self.Wc_in_param].to_numpy(),
                lambda data: data[self.PR_comp_param].to_numpy(),
                include_design_point=do_plot_design_point,
                include_off_design=do_plot_series)
        # self.dual_map_figure.tight_layout()
        self.dual_map_figure.savefig(self.get_map_figure_file_path(prefix, suffix, dual=True))