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
import matplotlib.pyplot as plt
from gspy.core.map import TMap
from scipy.interpolate import RegularGridInterpolator
from gspy.core.constants import OUTPUT_BREAK_ROW
#  WV 16-12-2026
from matplotlib.text import Text

# from gspy.core import sys_global as fg

class TTurboMap(TMap):
    def __init__(self, host_component, name, MapFileName, OL_xcol, OL_Ycol, ShaftString, Ncmapdes, Betamapdes):    # Constructor of the class
        super().__init__(host_component, name, MapFileName, OL_xcol, OL_Ycol)
        self.Ncmapdes = Ncmapdes
        self.Betamapdes = Betamapdes
        self.Betamap = None
        self.Ncmap = None
        self.Etamap = None
        self.Wcmapdes = None
        self.Wcmap = None
        self.PRmap = None
        self.ShaftString = ShaftString

        # Map scaling
        self.SFmap_Nc  = 1
        self.SFmap_Wc  = 1
        self.SFmap_PR  = 1
        self.SFmap_Eta = 1

        # v1.3 deterioration effects
        self.SF_wc_deter = 1
        self.SF_eta_deter = 1
        self.SF_pr_deter = 1

        # Dual plot axis
        self.secondary_plot_axis = None
        # The map figure object
        self.dual_map_figure = None

        # Map paramter naming
        # 1.1 WV bug fix
        # self.Nc_comp_param = f"Nc{self.ShaftString}"
        # 2.1
        # self.Nc_comp_param = f"Nc{self.host_component.station_in}"
        self.Nc_comp_param = f"Nc{self.host_component.id}"
        if self.OL_xcol != '':
            self.Wc_in_param = self.OL_xcol
        else:
            self.Wc_in_param = 'Wc' + str(self.host_component.station_in)
        if self.OL_ycol != '':
            self.PR_comp_param = self.OL_ycol
        else:
            # 2.1
            # self.PR_comp_param = 'PR_' + str(self.host_component.name)
            self.PR_comp_param = 'PR' + str(self.host_component.id)

    def _annotate_line_end(self, ax, x, y, text, which="last",
                            color="black", dx=4, dy=0, fontsize=7, with_box=True):
        # Argument "which" takes string values ["first","last"] to plot the value
        # at the start or at the end of the curve.
        import numpy as np
        x = np.asarray(x); y = np.asarray(y)
        m = np.isfinite(x) & np.isfinite(y)
        if not m.any():
            return
        xm = x[m]; ym = y[m]
        if which == "first":
            xi, yi = xm[0], ym[0]
        else:  # "last"
            xi, yi = xm[-1], ym[-1]

        bbox = dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.55) if with_box else None
        ax.annotate(text, xy=(xi, yi), xytext=(dx, dy), textcoords="offset points",
                    va="center", ha="left", fontsize=fontsize, color=color, bbox=bbox)

    @staticmethod
    def _format_nc_label(nc_value, with_prefix=False):
        """
        Format Nc with precision rule:
          - Nc < 500  -> 2 decimals
          - Nc >= 500 -> 0 decimals
        And optionally prefix with e.g. 'Nc=' on a separate line.
        Note that 500 is chosen for cutoff whether plotting decimals or not
        """
        if nc_value < 500:
            val_txt = f"{nc_value:.2f}"
        else:
            val_txt = f"{nc_value:.0f}"
        return f"Nc=\n{val_txt}" if with_prefix else val_txt



    @staticmethod
    def _get_nc_label_value(nc_value, sfmap_nc=1.0, use_scaling=True):
        if use_scaling:
            return nc_value / sfmap_nc
        return nc_value

    @staticmethod
    def _format_beta_label(beta_value, with_prefix=False):
        val_txt = f"{beta_value:.3f}".rstrip('0').rstrip('.')
        return f"β={val_txt}" if with_prefix else val_txt

    def _plot_beta_lines(self, ax, x_array, y_array, beta_label_side="end"):
        if not hasattr(self, "beta_values") or self.beta_values is None:
            return
        which = "first" if str(beta_label_side).lower() == "start" else "last"
        x_array = np.asarray(x_array)
        y_array = np.asarray(y_array)
        n_beta = len(self.beta_values)
        for index, beta_value in enumerate(np.asarray(self.beta_values, dtype=float)):
            x = x_array[:, index]
            y = y_array[:, index]
            # WV 16-12-2026: make Betalines more visible. After all, if not needed we already have the option to hide them
            # ax.plot(x, y, linewidth=0.25, linestyle='dotted', color='dimgray', zorder=2)
            ax.plot(x, y, linewidth=0.4, linestyle='dotted', color='black', zorder=2)
            label_txt = self._format_beta_label(beta_value, with_prefix=(index == (n_beta -1 )))
            dy = (index % 2) * 6 - 3
            self._annotate_line_end(
                ax, x, y,
                label_txt, which=which, color='dimgray', dx=4, dy=dy, fontsize=7
            )

    def _iter_operating_datasets(self):
        """Yield valid operating records grouped by output break rows."""
        table = self.simresultstable

        if table is None or table.empty:
            return

        break_rows = (
            table["Mode"]
            .astype(str)
            .str.strip()
            .str.lower()
            # .eq("<br>")
            .eq(OUTPUT_BREAK_ROW)
        )

        dataset_id = break_rows.cumsum()
        plot_rows = ~break_rows
        # Filter out rows with "Exception error" in the "Comment" column, if it exists
        if "Comment" in table.columns:
            error_rows = table["Comment"].astype(str).str.contains(
                "Exception error", regex=False, na=False
            )
            plot_rows = plot_rows & ~error_rows

        for _, dataset in table.loc[plot_rows].groupby(
            dataset_id[plot_rows],
            sort=False
        ):
            if not dataset.empty:
                yield dataset

    def _plot_operating_datasets(self, ax, x_getter, y_getter,
                                 include_design_point=True,
                                 include_off_design=True):
        """Plot every break-separated dataset with a different colour."""
        colors = plt.rcParams['axes.prop_cycle'].by_key().get('color', ['navy'])
        color_index = 0
        for dataset in self._iter_operating_datasets():
            modes = dataset['Mode'].astype(str).str.strip().str.upper()
            selected = dataset.loc[
                ((modes == 'DP') & include_design_point) |
                ((modes == 'OD') & include_off_design)
            ]
            if selected.empty:
                continue
            x = np.asarray(x_getter(selected), dtype=float)
            y = np.asarray(y_getter(selected), dtype=float)
            finite = np.isfinite(x) & np.isfinite(y)
            x, y = x[finite], y[finite]
            if x.size == 0:
                continue
            color = colors[color_index % len(colors)]
            color_index += 1
            if x.size == 1:
                is_dp = selected.loc[finite, 'Mode'].astype(str).str.strip().str.upper().iloc[0] == 'DP'
                ax.plot(x, y, linestyle='none', marker='s', markersize=8,
                        markerfacecolor='yellow' if is_dp else color,
                        markeredgecolor='black', markeredgewidth=1)
            else:
                ax.plot(x, y, linewidth=1.5, linestyle='solid', color=color)

    def ReadMap(self, filename):              # Abstract method, defined by convention only
        amaptype, amaptitle, amapfile = super().ReadMap(filename)
        # with self.file:
        if self.map_file is not None:
            line = self.map_file.readline()
            while 'REYNOLDS' not in line.upper():
                line = self.map_file.readline()
            RNI = np.empty(2, dtype=float)
            f_RNI = np.empty(2, dtype=float)
            items = line.split()
            RNI[0] = float(items[1].split("=", 1)[1])
            f_RNI[0] = float(items[2].split("=", 1)[1])
            RNI[1] = float(items[3].split("=", 1)[1])
            f_RNI[1] = float(items[4].split("=", 1)[1])
        return amaptype, amaptitle, amapfile

    def ReadNcBetaCrossTable(self, file, keyword):
        line = file.readline()
        while keyword not in line.upper():
            line = file.readline()
        line = file.readline()
        items = line.split()
        nccount1, betacount1  = divmod(float(items[0]),1)
        nccount = round(nccount1)-1
        betacount = round(betacount1*1000)-1

        beta_values = np.array(list(map(float, line.split()[1:])))
        # read any beta values from subsequent lines until all added
        while len(beta_values) < betacount:
            line = file.readline()
            beta_values = np.append(beta_values, np.array(list(map(float, line.split()[0:]))))

        nc_values = np.empty(nccount, dtype=float)
        fval_array = np.zeros((nccount, betacount), dtype=float)
        line = file.readline()
        inc = 0
        while line.strip():
            items = line.split()
            nc_values[inc] = float(items[0])
            # get a list of items from 1 or multiple lines
            line_value_items = items[1:]
            # read any items from subsequent lines for the same Nc until values for all Beta values added
            while len(line_value_items) < betacount:
                line = file.readline()
                line_value_items = line_value_items + line.split()
            # now assign all betacount items to the fval_array
            fval_array[inc] = list(map(float, line_value_items))

            # 1.6 WV check if need to read next line (avoid problems if no empty lines between cross tables)
            # line = file.readline()
            # inc +=1
            inc +=1
            if inc < nccount:
                line = file.readline()
            else:
                break
        return nc_values, beta_values, fval_array

    def ReadMapAndGetScaling(self, Ncdes, Wcdes, PRdes, Etades):
        self.ReadMap(self.map_filename)
        if self.map_file is not None:
            # get map scaling parameters
            # for Nc
            self.SFmap_Nc = Ncdes / self.Ncmapdes
            # for Wc
            self.Wcmapdes = self.get_map_wc((self.Ncmapdes, self.Betamapdes))
            self.SFmap_Wc = Wcdes / self.Wcmapdes
            # for PR
            self.PRmap = self.get_map_pr((self.Ncmapdes, self.Betamapdes))
            self.SFmap_PR = (PRdes - 1) / (self.PRmap - 1)
            # for Eta
            self.Etamap = self.get_map_eta((self.Ncmapdes, self.Betamapdes))
            self.SFmap_Eta = Etades / self.Etamap
            return self.SFmap_Nc, self.SFmap_Wc, self.SFmap_PR, self.SFmap_Eta
        else:
            return 1, 1, 1, 1

    def SetScaling(self, SF_Nc, SF_Wc, SF_PR, SF_Eta):
        self.SFmap_Nc = SF_Nc
        self.SFmap_Wc = SF_Wc
        self.SFmap_PR = SF_PR
        self.SFmap_Eta = SF_Eta

    def DefineInterpolationFunctions(self):
        self.get_map_wc = RegularGridInterpolator((self.nc_values, self.beta_values), self.wc_array, bounds_error=False, fill_value=None, method = 'cubic')
        self.get_map_eta = RegularGridInterpolator((self.nc_values, self.beta_values), self.eta_array, bounds_error=False, fill_value=None, method = 'cubic')
        self.get_map_pr = RegularGridInterpolator((self.nc_values, self.beta_values), self.pr_array, bounds_error=False, fill_value=None, method = 'cubic')

    def GetScaledMapPerformance(self, Nc, Beta_state):
        self.Ncmap = Nc / self.SFmap_Nc
        self.Betamap = Beta_state * self.Betamapdes
        wcmap = self.get_map_wc((self.Ncmap, self.Betamap))
        etamap = self.get_map_eta((self.Ncmap, self.Betamap))
        prmap = self.get_map_pr((self.Ncmap, self.Betamap))
        # v1.3 add % deltas for deterioration
        Wc = self.SFmap_Wc * wcmap          * self.SF_wc_deter
        Eta = self.SFmap_Eta * etamap       * self.SF_eta_deter
        PR = self.SFmap_PR * (prmap - 1)    * self.SF_pr_deter + 1
        return Wc, PR, Eta

    # Determine plot arrays, scaled or not
    def set_scaled_arrays(self, do_use_scaled_map = False):
        if do_use_scaled_map:
            self.NcArrayValues = self.nc_values * self.SFmap_Nc
            self.WcArrayValues = self.wc_array * self.SFmap_Wc
            # must scale around PR = 1
            self.PRArrayValues = (self.pr_array - 1) * self.SFmap_PR + 1
            self.EtaArrayValues = self.eta_array * self.SFmap_Eta
        else:
            self.NcArrayValues = self.nc_values
            self.WcArrayValues = self.wc_array
            self.PRArrayValues = self.pr_array
            self.EtaArrayValues = self.eta_array

    # Map plotting routine
    def PlotMap(self, use_scaled_map = False, do_plot_design_point = False, do_plot_series = False, nc_labels_use_scaling = True, *, prefix="", suffix="", text_scale=1.0):
        super().PlotMap(prefix=prefix, suffix=suffix, text_scale=text_scale)
        # Set map title
        map_title = self.name

        if do_plot_series or do_plot_design_point:
            use_scaled_map = True

        if use_scaled_map:
            map_title = map_title + ' (scaled to DP)'

        self.map_figure.suptitle(map_title)
        # WV 16-12-2026, reduce wasted space
        self.font_scale=1.6
        self.map_figure.subplots_adjust(top=0.94)

        self.set_scaled_arrays(use_scaled_map)

    # This plot consists of two subplots
    #  1.5 new eta_name parameter so we can also plot fan maps
    # def PlotDualMap(self, use_scaled_map = True, do_plot_design_point = True, do_plot_series = True):
    def PlotDualMap(self, eta_name = 'Eta_is_', use_scaled_map = False, do_plot_design_point = False, do_plot_series = False, nc_labels_use_scaling = True, *, prefix="", suffix="", text_scale=1.0):
        # Store plot under a different name, override map file name
        # reuse the map_figure_file_path and map size class parameters
        # 1.4
        # self.map_figure_file_path = './output/' + self.name + '_dual' + '.jpg'
        # 1.6.0.3 reverted
        # self.map_figure_file_path = self.out fu.output_dir_path / (self.name + '_dual' + '.jpg')
        # override default
        # 2.1 Dual-map filename is generated when saving the figure.
        # self.map_figure_file_path = self.map_figure_dir_path / (self.name + '_dual' + '.jpg')

        # Create the subplot graph for a split turbomachinary plot
        self.dual_map_figure, (self.main_plot_axis, self.secondary_plot_axis) = plt.subplots(
            2, 1,                # two rows, one column
            sharex=True,         # both panels share the same x-ticks
            figsize = self.map_size
        )

        # Set map title
        #  1.4 use name
        # map_title = self.MapFileName
        map_title = self.name

        if do_plot_series or do_plot_design_point:
            use_scaled_map = True

        if use_scaled_map:
            map_title = map_title + ' (scaled to DP)'

        self.dual_map_figure.suptitle(map_title)

        self.set_scaled_arrays(use_scaled_map)

    #  WV 16-12-2026
    def scale_figure_text(self):
        super().scale_figure_text()
        if self.dual_map_figure:
            for text in self.dual_map_figure.findobj(match=Text):
                text.set_fontsize(text.get_fontsize() * self.text_scale)
            self.dual_map_figure.tight_layout()
