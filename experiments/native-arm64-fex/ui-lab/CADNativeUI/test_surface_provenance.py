import unittest

from run_surface_provenance import compare


def row(stage,frame=10,pid=4,hwnd="0xf02a",surface=21,seed=8,rgb="b43",alpha="fb2"):
    return (f"CADNativeUI_S stage={stage} frame={frame} pid={pid} hwnd={hwnd} surface={surface} seed={seed} "
            f"rgb={rgb} alpha={alpha} pixels=640,480 roi=40,65,56,24")


class SurfaceProvenanceTests(unittest.TestCase):
    def test_alpha_normalization_is_distinct_from_rgb_loss(self):
        result = compare("\n".join([row("wine-dib",alpha="0",surface=0),row("iosurface-queued")]))
        self.assertEqual(result["compared"]["dib_to_queue"],1)
        self.assertEqual(result["anomalies"],[])

    def test_surface_reuse_after_enqueue_is_reported_at_appkit(self):
        result = compare("\n".join([row("iosurface-queued"),row("appkit-dequeue",seed=10,rgb="123")]))
        self.assertEqual(result["anomalies"][0]["edge"],"queue_to_appkit")
        self.assertEqual(result["anomalies"][0]["changed"],["rgb","seed"])

    def test_reuse_after_appkit_is_reported_before_layer_assignment(self):
        result = compare("\n".join([row("appkit-dequeue"),row("calayer-assigned",seed=10,rgb="456")]))
        self.assertEqual(result["anomalies"][0]["edge"],"appkit_to_layer")

    def test_concurrent_windows_and_processes_never_pair(self):
        result = compare("\n".join([row("iosurface-queued"),row("appkit-dequeue",hwnd="0xf101"),
                                     row("appkit-dequeue",pid=7)]))
        self.assertEqual(result["compared"]["queue_to_appkit"],0)
        self.assertEqual(result["anomalies"],[])

    def test_coalesced_layer_assignment_is_not_reported_as_corruption(self):
        result = compare("\n".join([row("appkit-dequeue",frame=9),row("appkit-dequeue"),
                                     row("calayer-assigned")]))
        self.assertEqual(result["compared"]["appkit_to_layer"],1)
        self.assertEqual(result["anomalies"],[])


if __name__ == "__main__":
    unittest.main()
