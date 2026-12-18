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

import gspy.core.utils as fu
from gspy.core.flow_state import TFlowState
from gspy.core.turbo_component import TTurboComponent
from gspy.core.compressormap import TCompressorMap


class TCompressor(TTurboComponent):
    def __init__(self,
                 *,
                 PRdes,
                 SpeedOption,
                 Bleeds=None,
                 wet_compression_effectiveness=0,   # 0 <= wet_compression_effectiveness <= 1, determines fraction of max compression power reduction
                                                    # benefit from evaporation during compression.
                                                    # if >0: in case liquid water present at inlet, allow evaporation during compression,
                                                    # otherwise liquid water is incompressible and will kept separately in the flow state and not be compressed
                 wet_compression_stepcount = 20,    # number of intermediate plytropic compression steps in case of wet compression
                 **kwargs):    # Constructor of the class
        super().__init__(**kwargs)
        # only call SetDPparameters in instantiable classes in init creator
        self.PRdes = PRdes
        self.SpeedOption = SpeedOption
        self.Bleeds = Bleeds
        if self.Bleeds != None:
            for bleed in self.Bleeds:
                bleed.fs_in = TFlowState.create_empty(self.system.gas,
                                              station_nr=bleed.station_in,
                                              # we are assuming not liquid water in the bleed flows, so also not in the cooling flows
                                              enable_liquid_water=False)
        self.wet_compression_effectiveness = wet_compression_effectiveness
        self.wet_compression_stepcount = wet_compression_stepcount
        self.fs_tmp_compression = TFlowState.create_empty(self.system.gas, station_nr=0, enable_liquid_water=True)

    # 1.6 virtual method CreateMap will be called in ancestor TTurboComponent
    # for either single map or series of maps in case of variable geometry with multipe maps for example
    def CreateMap(self, MapFilePath, shaft_id, Ncmapdes, Betamapdes):
        return TCompressorMap(self, self.name + '_map', MapFilePath, '', '', shaft_id, Ncmapdes, Betamapdes)

    def Run(self, mode, point_time):
        super().Run(mode, point_time)
        # note that fs_in_q is the flow state with Q added, if any...

        if mode == 'DP':
            self.fs_out, self.PW = self.fs_in_q.compress_real_eta(
                PR=self.PRdes,
                out=self.fs_out,
                eta=self.Etades,
                Polytropic_Eta=self.Polytropic_DP_eta,
                tmp=self.fs_tmp_compression,
                wet_effectiveness=self.wet_compression_effectiveness,
                wet_compression_n_steps=self.wet_compression_stepcount
            )

            # 1.6 WV
            # self.map.ReadMapAndSetScaling(self.Ncdes, self.Wcdes, self.PRdes, self.Etades)
            self.ReadTurboMapAndSetScaling()

            # add states and errors
            if self.SpeedOption != 'CS':
                # 1.5
                if self.shaft.istate == None:
                    # self.system.states = np.append(self.system.states, 1)
                    # self.istate_n = self.system.states.size-1
                    self.istate_n = self.system.add_state(self, 'N', 1.0)
                    self.shaft.istate = self.istate_n
                else:
                    # already assigned (e.g. by fan or compressor upstream in the gas path)
                    self.istate_n = self.shaft.istate
            # self.system.states = np.append(self.system.states, 1)
            # self.istate_beta = self.system.states.size-1
            self.istate_beta = self.system.add_state(self, 'Beta', 1.0)
            # error for equation fs_in.wc = wcmap
            # self.system.errors = np.append(self.system.errors, 0)
            # self.ierror_wc = self.system.errors.size-1
            self.ierror_wc = self.system.add_error(self, 'Wc', 0.0)
            # calculate parameters for output
            self.PR = self.PRdes
            self.W_map = self.fs_in.W
        else:
            if self.SpeedOption != 'CS':
                # self.N = self.owner.states[self.istate_n] * self.Ndes
                self.N = self.shaft.Nt
            self.Nc = self.N / fu.GetRotorspeedCorrectionFactor(self.fs_in)

            # 1.6 WV
            # self.Wc, self.PR, self.Eta = self.map.GetScaledMapPerformance(self.Nc, fsys.states[self.istate_beta])
            if self.control != None:
                  self.vg_angle = self.control.Get_outputvalue_from_schedule(self.Nc)
            self.Wc_map, self.PR, self.Eta = self.GetTurboMapPerformance(self.vg_angle, self.Nc, self.system.states[self.istate_beta])

            self.fs_out, self.PW = self.fs_in_q.compress_real_eta(
                PR=self.PR,
                out=self.fs_out,
                eta=self.Eta,
                Polytropic_Eta=False,  # OD eta always isentropic
                tmp=self.fs_tmp_compression,
                wet_effectiveness=self.wet_compression_effectiveness,
                wet_compression_n_steps=self.wet_compression_stepcount
            )

            self.W_map = self.Wc_map / fu.GetFlowCorrectionFactor(self.fs_in)
            self.system.errors[self.ierror_wc ] = (self.W_map - self.fs_in.W) / self.fs_in_des.W

            # set out flow rate to W according to map
            # may deviate from self.fs_in.mass during iteration: this is to propagate the effect of mass flow error
            # to downstream components for more stable convergence in the solver (?)
            self.fs_out.W_gas = self.W_map
            # self.fs_out.W_gas = (self.W_map + self.fs_in.mass)/2
            # self.fs_out.W_gas = self.fs_in.mass

        # v1.2 correction for bleed flows
        total_all_bleed_fractions = 0
        dHW_bleeds_total = 0
        # dHW due to compression from fs_in_q
        dHW_no_bleeds = self.fs_out.H_total - self.fs_in_q.H_total
        dP = self.fs_out.P - self.fs_in_q.P
        if self.Bleeds != None:
            for bleed in self.Bleeds:
                total_all_bleed_fractions += bleed.bleedfraction
                # dHW = dHW + (1 - bleed.dPfactor) * dH * Wbleed
                # bleed.fs_in.TPY = self.fs_in_q.T, self.fs_in_q.P, self.fs_in_q.Y
                # bleed.fs_in.scale_mass(bleed.bleedfraction * self.fs_in.W)
                # bleed.fs_in.copy_from(self.fs_in_q, bleed.station_in, scale_W = bleed.bleedfraction, overrule_enable_liquid_water=False)


                # Compress Wbleed to bleed point
                #  2.1
                # dHW1 = fu.Compression(self.fs_in, bleed.fs_in, (self.fs_in.P+dP*bleed.dPfactor)/self.fs_in.P, self.Eta,
                #                       self.Polytropic_DP_eta if mode=='DP' else 0)
                # note that we are not using fs_in_q. Any Q added to bleed flow will only be added to bleed.fs_out
                bleed.fs_in, dHW_bleed = self.fs_in.compress_real_eta(
                    PR=(self.fs_in.P+dP*bleed.dPfactor)/self.fs_in.P,
                    out=bleed.fs_in,
                    eta=self.Eta,
                    # # fd_out is set according to W_map, so also scale the bleed flows to W_map (increases numerical stability)
                    # W_out=bleed.bleedfraction*self.fs_in.W,
                    W_out=bleed.bleedfraction*self.W_map,
                    Polytropic_Eta=self.Polytropic_DP_eta if mode=='DP' else False,
                    tmp=self.fs_tmp_compression,
                    wet_effectiveness=self.wet_compression_effectiveness,
                    wet_compression_n_steps=self.wet_compression_stepcount
                )

                #  add to station conditions dictionary
                self.system.gaspath_flowstates[bleed.station_in] = bleed.fs_in

                # now delta of compression power due to the bleed is
                dHW_bleeds_total = dHW_bleeds_total + dHW_bleed
                # run the bleed flow run code (default is simply the TGasPath method, sets bleed.fs_out to bleed.fs_in)
                bleed.Run(mode, point_time)
            #  correct outgoing mass flow rate
            self.fs_out.scale_mass(1 - total_all_bleed_fractions)
            # power is the power w/o bleeds scaled back to the mass flow minus bleeds, plus the power for the bleeds
            self.PW = dHW_no_bleeds*(1 - total_all_bleed_fractions) + dHW_bleeds_total

        self.shaft.PW_sum = self.shaft.PW_sum - self.PW

        #  WV 16-12-2026
        self.SM = self.map.SurgeMargin(self.fs_in.Wc, self.PR)

        self.Add_Q_to_fs_out()

        return self.fs_out

    # v1.2
    def PrintPerformance(self, mode, point_time):
        super().PrintPerformance(mode, point_time)
        if self.Bleeds != None:
            for bleed in self.Bleeds:
                bleed.PrintPerformance(mode, point_time)

    # 2.0.0.0
    def get_outputs(self):
        out = super().get_outputs()
        out[f"SM{self.id}%"] = self.SM
        if self.Bleeds != None:
            for bleed in self.Bleeds:
                out.update(bleed.get_outputs())
        return out

    def get_output_units(self):
        units = super().get_output_units()
        if self.Bleeds != None:
            for bleed in self.Bleeds:
                units.update(bleed.get_output_units())
        return units
