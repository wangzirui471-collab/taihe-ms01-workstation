"""用"已知宽度的板"标定相机内参（fx=fy），结果写 files\\config\\intrinsics.json。

为什么需要这一步：厂商 SDK 不给内参，没有焦距就无法把像素差换算成米。做法是
把一块已知宽度 W 的平板**正对相机**放在已知距离 Z，量出它在画面里的像素宽 w，
则 fx = w·Z/W。假设方形像素（fy=fx）、主点在画面中心 —— 这两条是假设，
会写进输出的 source 字段，别当成厂商标定值。

两种用法：

    # 交互：点画面里板的左边缘、再点右边缘
    python calibrate_intrinsics.py --image board.png --width-cm 30 --distance-cm 150

    # 已知像素宽（比如从标注工具量出来的），不开窗口
    python calibrate_intrinsics.py --image board.png --width-cm 30 --distance-cm 150 \
        --pixel-width 300 --out ..\\config\\intrinsics.json

标定完重连一次"本机识别"，关节角度就从"96°平"（图像平面角）变成"96°"（三维夹角），
两点距离也从"轴向差"变成真实三维距离。
"""
import argparse
from pathlib import Path
import sys

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pose_metrics import Intrinsics      # noqa: E402

WINDOW = 'calibrate intrinsics | click left then right edge, Esc cancels'


def pick_edges(image_path):
    image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise SystemExit(f'读不出图片：{image_path}')
    height, width = image.shape[:2]
    scale = 1.0 if width <= 1000 else 1000.0 / width
    shown = cv2.resize(image, None, fx=scale, fy=scale) if scale != 1.0 else image.copy()
    points = []

    def on_mouse(event, x, y, *_):
        if event == cv2.EVENT_LBUTTONDOWN and len(points) < 2:
            points.append((x / scale, y / scale))
            if len(points) == 1:
                cv2.circle(shown, (x, y), 5, (0, 255, 255), -1)
            else:
                first = (int(points[0][0] * scale), int(points[0][1] * scale))
                cv2.circle(shown, (x, y), 5, (0, 255, 255), -1)
                cv2.line(shown, first, (x, y), (0, 255, 255), 2)
                pixel_width = abs(points[1][0] - points[0][0])
                label = f'{pixel_width:.1f} px'
                cv2.putText(shown, label, (min(first[0], x), min(first[1], y) - 10),
                            cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 255, 255), 2)

    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(WINDOW, on_mouse)
    print('点板上左边缘，再点右边缘；Esc 取消。')
    while True:
        cv2.imshow(WINDOW, shown)
        key = cv2.waitKey(20) & 0xFF
        if key == 27:
            cv2.destroyAllWindows()
            raise SystemExit('已取消，未写入任何文件')
        if key in (13, 32) and len(points) == 2:
            break
    cv2.destroyAllWindows()
    return abs(points[1][0] - points[0][0]), image.shape[1], image.shape[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', type=Path, required=True, help='板子正对相机的图片（IR 或普通图都行）')
    parser.add_argument('--width-cm', type=float, required=True, help='板的实际宽度')
    parser.add_argument('--distance-cm', type=float, required=True, help='镜头到板面的实际距离')
    parser.add_argument('--pixel-width', type=float, default=None,
                        help='已知的像素宽度；不给就开窗口点两次')
    parser.add_argument('--out', type=Path, default=None,
                        help='写到哪；默认 <仓库>/files/config/intrinsics.json')
    args = parser.parse_args()
    if args.width_cm <= 0 or args.distance_cm <= 0:
        raise SystemExit('宽度和距离都必须大于 0')

    image = cv2.imread(str(args.image), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise SystemExit(f'读不出图片：{args.image}')
    height, width = image.shape[:2]
    if args.pixel_width is not None:
        if args.pixel_width <= 0 or args.pixel_width > width:
            raise SystemExit(f'像素宽度必须在 0..{width} 之间')
        pixel_width = args.pixel_width
    else:
        pixel_width, width, height = pick_edges(args.image)

    intrinsics = Intrinsics.from_known_width(args.width_cm / 100.0, args.distance_cm / 100.0,
                                             pixel_width, width, height)
    target = args.out or Path(__file__).resolve().parents[1] / 'config' / 'intrinsics.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    intrinsics.save(target)
    print(f'pixel_width={pixel_width:.1f}px 板宽={args.width_cm}cm 距离={args.distance_cm}cm')
    print('内参 ' + intrinsics.describe())
    print(f'已写入 {target}')
    print('提醒：主点按画面中心估计，不是厂商标定；换镜头、改分辨率或改裁剪都要重标。')


if __name__ == '__main__':
    main()
