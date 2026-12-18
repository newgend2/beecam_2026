# insect_r7_roi3040

YOLO11n detector with one class, `insect` (Bombus and other insects merged). Input is 640x640. It was trained on the centre
3040x3040 crop of the 4056x3040 IMX500 frame (x 508..3548), resized to 640 (dataset `roi3040_640_v1_insect`).
Run the camera with its inference ROI on that same centre square.

- Source weights: `bombus_cascade/runs/detector/pi640_roi_r7_insect/weights/last.pt`
  sha256 `d33a74fa4863216a21ad4d9694bba4481ad7e731ab4e06f6fda2fed5b867bd64`
- Export: 2026-12-11, Ultralytics 8.4.102 `format=imx`, int8 PTQ (MCT 2.4.5), NMS in graph (score floor 0.01, IoU 0.7,
  max_det 300). Calibrated on 308 training crops only (no development or test images).
- packerOut.zip sha256 `2f0498367b0d85a73ceb3bdab4662f5915e8ee4894d916d45dbe471ba2b7fa8a`
- network.rpk sha256 `6e442e05b5f0251ade570e475e268d1a91ea712b430133138ccfe78259e88667`
  (packaged 2026-12-18 on cam-12 with imx500-tools 0~20241022+2-1)
- Threshold: 0.5035 is the frozen fp32 development threshold. The int8 model scores a little lower: on a development sample,
  int8 at about 0.40 matches the fp32 recall at 0.5035. Pick the camera threshold on full development.
- Held-out test with corrected labels, at the frozen development threshold: P 92.2%, R 86.0% (Bombus R 95.9%, other insects R 84.2%).
