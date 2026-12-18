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

import math
from abc import ABC, abstractmethod
from bisect import bisect_left
import cantera as ct
# import gspy.core.sys_global as fg
import gspy.core.utils as fu
import gspy.core.shaft as fshaft
import gspy.core.turbomap as TMap
from gspy.core.gaspath import TGaspath
from pathlib import Path
from gspy.core.turbomap import TTurboMap

class TTurboComponent(TGaspath):
    def __init__(self,
                 *,
                 shaft_id,
                 Ndes,
                 Etades,
                 Ncmapdes,
                 Betamapdes,
                 Polytropic_DP_eta: bool = False,
                 **kwargs):
        super().__init__(**kwargs)

        self.shaft_id = shaft_id
        self.Ndes = Ndes
        self.N = Ndes
        self.Nc = None

        # 1.6
        self.Ncmapdes = Ncmapdes
        self.Betamapdes = Betamapdes
        self.map = None # to be assigned later
        self.maps_by_angle = None
        self.vg_angle_des = None
        self.vg_angle = None
        self.istate_beta = None

        self.W = None # W is mass flow of component, e.g. according to map

        self.Etades = Etades
        self.Eta = None
        # v1.4
        self.Polytropic_DP_eta = Polytropic_DP_eta  # default DP eta is assumed isentropic, if self.Polytropic_Eta == 1, polytropic (OD always OD)

        self.PW = None
        # 1.6.0.8
        self.DHW = None

        # 1.6 Wilfried Visser, to accomodate multi-map functionality for variable geometry
        # VGparvalue is set from outside (manually of via TControl component) determining the maps in the MapFileNames list to be used for interpolation
        # type-dependent behavior for MapFileNames (renamed here from 'MapFileName' in TGaspath)
        if isinstance(self.map_filename, dict):
            # MapFileName_or_dict holds VGparvaluedes in element 'design_angle' and a list of mapfilename, VGpasvalues in "maps"
            # MapFileNames is list of tuples : Map file path, VGparvalue (e.g. VSV / VIGV angle, VBV position)
            self.vg_angle_des = self.map_filename['design_angle']           # tuple[0] holds the VGpasvalue in the design point (for scaling map in DP calculation)
            self.vg_angle =self.vg_angle_des
            self.MapFileName = None

            self.maps_by_angle: dict[float, TTurboMap] = {}
            maps_dict = self.map_filename["maps"]
            for angle in sorted(maps_dict):
                fn = Path(maps_dict[angle])
                if not fn.exists():
                    raise FileNotFoundError(f"Map file for angle {angle} not found: {fn}")
                # You implement/own this constructor (or whatever you call it)
                self.maps_by_angle[angle] = self.CreateMap(fn, shaft_id, Ncmapdes, Betamapdes)

                # VGparvaluedes must be one of the VGparvalue in the MapFileNameList (typically the value corresponding to the design point map),
                # so we can set scale factors, check if this is the case
                # check if this is the design map (for scaling)
                if math.isclose(angle, self.vg_angle_des, rel_tol=0.0, abs_tol=1e-6):
                    self.map = self.maps_by_angle[angle]    # map is design point map used for scaling
                    self.MapFileName = fn                   # mapfile used for scaling
            self.vg_angles = sorted(self.maps_by_angle)

            if self.MapFileName == None:
                raise TypeError(
                    "VGparvaluedes does not match any of the VGpasvalue's in the MapFileNames list")

        elif self.map_filename == '':
            # no map file name specified, e.g. for fan with 2 separate maps (core and duct)
            pass
        # single map from single map file path
        elif isinstance(self.map_filename, (str, Path)):
            # MapFileName_or_dict is just a single map file name/path
            # Normalize to Path internally (best practice)
            self.MapFileName = Path(self.map_filename)
            self.map = self.CreateMap(self.MapFileName, shaft_id, Ncmapdes, Betamapdes)
        else:
            raise TypeError(
                "MapFileNames must be a str, pathlib.Path, or a tuple with 0) VGparvaluedesign, and 1) list of (VGparvalue, MapFileName)"
            )

        # 2.1 if shaft not existing yet, create shaft and assume shaft Ntdes = Ndes, assign I = 0 here (specify turbomachinery with an I value)
        if all(shaft.shaft_id != shaft_id for shaft in self.system.shaft_list):
            self.system.shaft_list.append(fshaft.TShaft(system=self.system,
                                                       shaft_id=shaft_id,
                                                       name=self.name + ' shaft ' + str(shaft_id),
                                                       Ntdes=self.Ndes, # shaft design speed
                                                       I=0          # shaft moment of inertia kg.m2
                                                       ) )

    # 1.6 WV
    # @abstractmethod  not abstract: not implemented in TFan child class
    def CreateMap(self, MapFilePath, shaft_id, Ncmapdes, Betamapdes):
        # raise NotImplementedError
        pass

    # 1.6 WV
    # 2.1 Wc may be set in case of cooling flow in turbine affecting  Wc (then fs_in.Wc <> Wc for the turbine map)
    def ReadTurboMapAndSetScaling(self, Wc = None):
        if Wc is None:
            Wc = self.fs_in_des.Wc
        if self.maps_by_angle == None:  # single map only in map object
            # self.map.ReadMapAndGetScaling(self.Ncdes, self.Wcdes, self.PRdes, self.Etades)
            # self.map.ReadMapAndGetScaling(self.Ncdes, self.fs_in_des.Wc, self.PRdes, self.Etades)
            self.map.ReadMapAndGetScaling(self.Ncdes, Wc, self.PRdes, self.Etades)
        else:
            # scale the desig point map
            # SFnc, SFwc, SFpr, SFeta = self.map.ReadMapAndGetScaling(self.Ncdes, self.fs_in_des.Wc, self.PRdes, self.Etades)
            SFnc, SFwc, SFpr, SFeta = self.map.ReadMapAndGetScaling(self.Ncdes, Wc, self.PRdes, self.Etades)
            # now copy the scaling factors to the other maps

            for angle, tmap in self.maps_by_angle.items():
                # only scale the map (i.e. the design point map)
                if not (tmap is self.map):
                    tmap.ReadMap(tmap.map_filename)
                    tmap.SetScaling(SFnc, SFwc, SFpr, SFeta)

    # 1.6 WV
    def GetTurboMapPerformance(self, vg_angle, Nc, Beta):
        if vg_angle == None:  # single map only in map object
            Wc, PR, Eta = self.map.GetScaledMapPerformance(Nc, Beta)
            return Wc, PR, Eta
        else:
            i = bisect_left(self.vg_angles, vg_angle)

            if i == 0:                  # take first map (also if angle beyond the range)
                Wc, PR, Eta = self.maps_by_angle[self.vg_angles[0]].GetScaledMapPerformance(Nc, Beta)
                return Wc, PR, Eta

            if i == len(self.vg_angles):   # take last map (also if angle beyond the range)
                Wc, PR, Eta = self.maps_by_angle[self.vg_angles[-1]].GetScaledMapPerformance(Nc, Beta)
                return Wc, PR, Eta

            a0, a1 = self.vg_angles[i - 1], self.vg_angles[i]
            Wc0, PR0, Eta0 = self.maps_by_angle[a0].GetScaledMapPerformance(Nc, Beta)
            Wc1, PR1, Eta1 = self.maps_by_angle[a1].GetScaledMapPerformance(Nc, Beta)

            w = (vg_angle - a0) / (a1 - a0)
            Wc = (1 - w) * Wc0 + w * Wc1
            PR = (1 - w) * PR0 + w * PR1
            Eta = (1 - w) * Eta0 + w * Eta1
            return Wc, PR, Eta

    def PlotMaps(self, prefix="", suffix="", text_scale = 1.0): # Plot performance in map(s) override to add dual plotting option
        super().PlotMaps(prefix=prefix, suffix=suffix, text_scale=text_scale)
        if self.map != None:
            self.map.PlotDualMap(use_scaled_map = True, do_plot_design_point = True, do_plot_series = True, prefix=prefix, suffix=suffix, text_scale=text_scale)
            # 1.4
            # print(self.name + " map (dual) with operating curve saved in " + self.map.map_figure_file_path)
            print(f"{self.name} map (dual) with operating curve saved in {self.map.map_figure_file_path}")

    def Run(self, mode, point_time):
        super().Run(mode, point_time)
        if mode == 'DP':
            self.Ncdes = self.Ndes / fu.GetRotorspeedCorrectionFactor(self.fs_in)
            self.Nc = self.Ncdes
            self.Eta = self.Etades
            self.shaft = self.system.get_shaft(self.shaft_id)
            self.vg_angle = self.vg_angle_des

    #  2.0
    def print_map_data(self, map, mode):
        if map.Ncmap!= None:
            print(f"\tMap Corr Rotor speed : {map.Ncmap:.4f} rpm")
        if map.Wcmapdes!= None:
            print(f"\tDP Map Corr mass flow : {map.Wcmapdes:.3f} kg/s")
        if map.Wcmap!= None:
            print(f"\tMap Corr mass flow : {map.Wcmap:.3f} kg/s")
        if map.PRmap!= None:
            print(f"\tPR map : {map.PRmap:.4f}")
        if map.Etamap!= None:
            print(f"\tEta map : {map.Etamap:.4f}")
        if mode == 'DP':
            print(f"\tSFmap Nc : {map.SFmap_Nc :.4f}")
            print(f"\tSFmap Wc : {map.SFmap_Wc :.4f}")
            print(f"\tSFmap PR : {map.SFmap_PR :.4f}")
            print(f"\tSFmap Eta: {map.SFmap_Eta :.4f}")

    def PrintPerformance(self, mode, point_time):
        super().PrintPerformance(mode, point_time)
        print(f"\tRotor speed  : {self.N:.0f} rpm")
        print(f"\tCorr Rotor speed : {self.Nc:.0f} rpm")
        if self.map != None:
            self.print_map_data(self.map, mode)

        if self.Etades != None:
            print(f"\tEta des : {self.Etades:.4f}")
            print(f"\tEta     : {self.Eta:.4f}")

        print(f"\tPW : {self.PW:.1f}")

    # 2.0.0.0
    def get_outputs(self):
        out = super().get_outputs()

        out[f"N{self.shaft_id}"] = self.N
        # 2.1
        # out[f"Nc{self.station_in}"] = self.Nc
        out[f"Nc{self.id}"] = self.Nc
        out[f"N{self.shaft_id}%"] = self.N/self.Ndes*100
        # 2.1
        # out[f"Nc{self.station_in}%"] = self.Nc/self.Ncdes*100
        out[f"Nc%{self.id}"] = self.Nc/self.Ncdes*100

        # 1.5
        if self.Eta != None:
            out[f"Eta_is{self.id}"] = self.Eta

        # 1.6 WV
        if self.vg_angle_des !=None:
            out[f"vg_angle{self.id}"] = self.vg_angle

        # 2.0 OK
        out[f"TQ{self.id}"] = self.PW / (2 * math.pi * self.N / 60) if self.PW != None and self.N != None else None

        out[f"PW{self.id}"] = self.PW/1000

        return out

    def get_output_units(self):
        units = super().get_output_units()

        units[f"N{self.shaft_id}"] = "[rpm]"
        units[f"Nc{self.id}"] = "[rpm]"
        units[f"N{self.shaft_id}%"] = "[%]"
        units[f"Nc%{self.id}"] = "[%]"

        # 1.5
        if self.Eta != None:
            units[f"Eta_is{self.id}"] = "[-]"

        # 1.6 WV
        if self.vg_angle_des !=None:
            units[f"vg_angle{self.id}"] = "[degr]"

        # 2.0 OK
        units[f"TQ{self.id}"] = "[Nm]"

        units[f"PW{self.id}"] = "[kW]"

        return units