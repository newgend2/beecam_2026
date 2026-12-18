#!/usr/bin/env python3
"""On-camera check of the crop + ROI mapping path, no insect needed.

Stop the service first:  sudo systemctl stop beecam.service
Run:  python3 ~/setup/tools/test_crop_pipeline.py --config ~/data/configs/camera_config_final.ini --out ~/crop_test

It starts the camera exactly as the service does, takes one real frame, makes
three fake detections at known places inside the centre ROI, saves the full
frame and the crops through the production save code, then checks that each
crop's pixels match the same region of the full frame and that the boxes land
where the normalized model coords say they should.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, "/home/pi/beecam/camera")
import numpy as np  # noqa: E402
import cv2  # noqa: E402
import beecam_capture_final as b  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="/home/pi/data/configs/camera_config_final.ini")
    ap.add_argument("--out", default=os.path.expanduser("~/crop_test"))
    args = ap.parse_args()

    b.cfg = b.read_config(args.config)
    b.cfg.save_root = args.out
    b.cfg.save_mode = "both"
    b.cfg.write_detections_csv = True
    os.makedirs(args.out, exist_ok=True)

    b.build_camera_objects()
    b.picam2.start(b.preview_config, show_preview=False)
    b.configure_inference_roi()
    print("ROI", b.inference_roi, "sensor", b.sensor_size, "input", b.imx500.get_input_size())
    print("main cfg", b.picam2.camera_configuration()["main"])
    time.sleep(3)

    # (y0, x0, y1, x1) normalized to the model input = the ROI square
    fake = [((0.45, 0.45, 0.55, 0.55), 0.91),   # centre
            ((0.02, 0.02, 0.06, 0.08), 0.55),   # top-left corner of the ROI
            ((0.90, 0.85, 0.99, 0.98), 0.42)]   # bottom-right corner of the ROI
    req = b.picam2.capture_request()
    try:
        md = req.get_metadata()
        print("ScalerCrop", md.get("ScalerCrop"))
        dets = [b.Detection(c, 0, conf, md) for c, conf in fake]
        for d, (c, _) in zip(dets, fake):
            rx, ry, rw, rh = b.roi_in_main_pixels(*b.picam2.camera_configuration()["main"]["size"])
            expect = (rx + c[1] * rw, ry + c[0] * rh, (c[3] - c[1]) * rw, (c[2] - c[0]) * rh)
            err = max(abs(a - e) for a, e in zip(d.main_box, expect))
            print(f"main_box {tuple(round(v, 1) for v in d.main_box)} expected {tuple(round(v, 1) for v in expect)} max_err_px {err:.1f}")
            assert err < 3, "box mapping wrong"
        job = b.SaveJob(stem="croptest", image_path=os.path.join(args.out, "croptest_full.jpg"),
                        detection_count=len(dets), request=req, detections=dets,
                        queued_monotonic=None, queued_wall=None, frame_age_ms=None)
        t = time.monotonic()
        b.save_detection_outputs(job)
        print(f"save_detection_outputs {1000 * (time.monotonic() - t):.0f} ms (full + {len(dets)} crops)")
    finally:
        req.release()
        b.picam2.stop()

    full = cv2.imread(os.path.join(args.out, "croptest_full.jpg"))
    print("full frame", full.shape, "mean", round(float(full.mean()), 1))
    import csv
    day_dir = os.path.join(args.out, time.strftime("%Y-%m-%d"))
    with open(os.path.join(day_dir, "detections.csv")) as f:
        rows = list(csv.DictReader(f))
    overlay = full.copy()
    rx, ry, rw, rh = (int(round(v)) for v in b.roi_in_main_pixels(full.shape[1], full.shape[0]))
    cv2.rectangle(overlay, (rx, ry), (rx + rw, ry + rh), (255, 160, 58), 8)
    ok = True
    for r in rows:
        crop = cv2.imread(os.path.join(day_dir, "crops", r["crop_file"]))
        x0, y0, x1, y1 = (int(r[k]) for k in ("crop_x0", "crop_y0", "crop_x1", "crop_y1"))
        ref = full[y0:y0 + crop.shape[0], x0:x0 + crop.shape[1]]
        diff = float(np.abs(crop.astype(int) - ref.astype(int)).mean())
        # Also compare against a 16 px shifted region: must be clearly worse unless the image is flat.
        sh = full[y0 + 16:y0 + 16 + crop.shape[0], x0 + 16:x0 + 16 + crop.shape[1]]
        diff_shift = float(np.abs(crop[: sh.shape[0], : sh.shape[1]].astype(int) - sh.astype(int)).mean())
        print(f"{r['crop_file']}: crop {crop.shape} rect {(x0, y0, x1, y1)} mean|diff| vs full {diff:.2f} (16px shift {diff_shift:.2f})")
        ok &= diff < 6.0
        bx, by, bw, bh = (float(r[k]) for k in ("box_x", "box_y", "box_w", "box_h"))
        cv2.rectangle(overlay, (int(bx), int(by)), (int(bx + bw), int(by + bh)), (40, 224, 40), 6)
        cv2.rectangle(overlay, (x0, y0), (x1, y1), (0, 0, 255), 4)
    cv2.imwrite(os.path.join(args.out, "overlay.jpg"), cv2.resize(overlay, (1014, 760), interpolation=cv2.INTER_AREA))
    print("RESULT", "PASS" if ok else "FAIL", "overlay:", os.path.join(args.out, "overlay.jpg"))


if __name__ == "__main__":
    main()
