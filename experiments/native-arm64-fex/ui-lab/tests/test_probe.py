"""All real algorithms exercised with simulated traces and mock clock; no screen/guest runtime."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

import probe
M=probe.MS


def rows(p, r):
    p.write_text("".join(json.dumps(x)+"\n" for x in r))


class ProbeTest(unittest.TestCase):
    def fixtures(self, folder, synchronized=True):
        t=18000*M
        conv=2*M
        changes={0:(100,100),20:(120,110),120:(120,110),300:(120,110),330:(120,110)}
        native=[dict(kind="native",ns=t+i*M,found=True,bounds_points=[0,0,*size]) for i,size in changes.items()]
        def win(i,w=240,h=220,edge=200):
            return dict(kind="guest",qpc_ns=t+i*M-conv,f=[0,0,w,h,192,1,"f"],m=[0,0,w,h,192,1,"m"],p=[150,0,edge,h,192,1,"p"])
        guest=[win(2,200,200),win(21,200,200,210),win(34,240,220,240),win(80,240,220,240)]
        def region(h,blank=0,mean=80,changed=False):
            return dict(hash=h,white=blank,black=0,transparent=0,mean_luma=mean,changed=changed)
        def pic(i,h="pane",blank=0,mean=80,changed=False):
            return dict(kind="sck",ns=t+i*M,regions={"model":region("model"),"pane":region(h,blank,mean,changed)})
        pics=[pic(0),pic(30,"other",changed=True),pic(301),pic(315,"black-out",1,250,True),pic(329,"pane",changed=True)]
        rows(folder/"host.ndjson",native+pics+[{"kind":"host_end"}])
        rows(folder/"guest.ndjson",guest+[{"kind":"guest_end"}])
        probe.save(folder/"clock.json",dict(trusted=synchronized,offset_ns=conv if synchronized else None,offset_interval_ns=[conv,conv]))

    def test_examples(self):
        for synchronized in (True,False):
            with tempfile.TemporaryDirectory(dir=probe.HERE,prefix="selftest-") as f:
                folder=Path(f)
                self.fixtures(folder,synchronized)
                a=probe.analyze(folder)
                ep,=a["native_episodes"]
                self.assertEqual(ep["native_first_to_guest_first_ms"],14 if synchronized else None)
                self.assertEqual(ep["first_observation_difference_interval_ms"],[1,34] if synchronized else None)
                self.assertEqual(ep["first_observed_image_change_after_native_ms"]["pane"],10)
                self.assertEqual(a["guest_layout"]["edge_error_over_2_px_samples"],1)
                self.assertEqual(len(a["stable_geometry_ab_a_flicker_candidates"]),1)
                self.assertEqual(a["stable_geometry_ab_a_flicker_candidates"][0]["region"],"pane")
                self.assertTrue(a["host_ends"] and a["guest_ends"])

    def test_clock_interval(self):
        with tempfile.TemporaryDirectory(dir=probe.HERE,prefix="selftest-") as f:
            p=Path(f)
            fake=p/"mock.py"
            injected=17*M
            fake.write_text("import sys,time\nfor line in sys.stdin:\n print(f'SYNC {int(line)} {time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW) - "+str(injected)+"}',flush=True)\n")
            got=probe.synchronize([sys.executable,str(fake)],{},p/"stderr.log")
            self.assertTrue(got["trusted"],got)
            lo,hi=got["offset_interval_ns"]
            self.assertLessEqual(lo,injected)
            self.assertGreaterEqual(hi,injected)

if __name__=="__main__":
    unittest.main()
