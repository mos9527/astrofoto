# astro

天文摄影处理脚本集。目前收录 [moon_stack.py](moon_stack.py)，用一组手持连拍的 Sony ARW 照片生成月面堆栈、锐化成片和同倍率对比图。

拍摄时，月亮可以在画面里移动。只要每帧都收下了完整月盘，且能看清一部分共同的月面纹理，脚本就能尝试对齐。**如果想自己修图，直接取 `stack.tif`。如果想看堆栈到底有没有用，先看 `same_settings.png`。**

## 快速开始

准备好 [uv](https://docs.astral.sh/uv/) 和能打开你相机 RAW 文件的 [darktable](https://www.darktable.org/install/)。以下命令在 Windows PowerShell 下使用，实测环境为 Python 3.13、darktable 5.6.2 和 Sony ILCE-7M5。

```powershell
git clone https://github.com/mos9527/astro.git
cd astro
uv run --python 3.13 --script moon_stack.py --help
```

### 一组连拍放在一个文件夹里

把同一次连拍的 **3 至 64 张 ARW** 放进一个文件夹。先用 `--dry-run` 核对张数、焦距和曝光，再跑第二条命令。把示例路径换成自己的目录。

```powershell
uv run --python 3.13 --script moon_stack.py --input "D:\Photos\Moon" --dry-run
uv run --python 3.13 --script moon_stack.py --input "D:\Photos\Moon" --out .\Moon_results
```

脚本只读取这一层目录里的 ARW，忽略配套 JPEG。省略 `--groups` 时，所有 ARW 都算一组，文件可以改过名。每组内的焦距、光圈、快门和 ISO 必须一致。

### 直接从存储卡选两段

假设第一段是 `DSC00100.ARW` 到 `DSC00112.ARW`，第二段是 `DSC00120.ARW` 到 `DSC00139.ARW`。用逗号分组，首尾两张都算在内。

```powershell
uv run --python 3.13 --script moon_stack.py --input "E:\DCIM\100MSDCF" --groups "100-112,120-139" --out .\Moon_results_card --cache .\Moon_cache
```

编号模式识别 `DSC` 或 `_DSC` 加五位数字的 ARW，忽略大小写。编号不能缺失或重叠。如果中间删过片，把需要的照片挑进单独目录，用第一种方式运行。

**原片只读。** 脚本只向 darktable-cli 传递临时副本，使用独立配置，不加载原片旁的 XMP。照片处理在本机完成。首次运行时 uv 可能需要下载 Python 和依赖。输出目录必须是新目录，输出和缓存都要放在输入目录之外。

## 怎么看结果

每组按焦距建立子目录，例如 `443mm/`。遇到相同焦距的下一组时，目录名会加上首帧文件名。

| 文件 | 用途 |
| --- | --- |
| `comparison.png` | 从左到右依次为单张、未锐化堆栈、最终成片。下排为 1∶1 局部裁切 |
| `same_settings.png` | 单张和堆栈使用相同的锐化、调色参数。放大到 100% 看月海颗粒和月缘小坑 |
| `stack.tif` | 已配准、未锐化的 16 位 RGB TIFF，适合继续在 darktable 或 AstroSurface 里处理 |
| `finished.tif`、`finished.png` | 锐化调色后的 16 位成片和 8 位预览 |
| `single_*.tif` | 入选帧中细节分数最高的单张，经显影和中心裁切，保留原始像素网格 |
| `frames.csv` | 每张照片的月盘圆心、半径、配准相关性、残差、相对细节分数和堆栈权重 |
| `portrait_sky_*.tif`、`.jpg` | ISO ≥ 6400 且构图允许时额外生成的 4∶5 竖幅合成。月面用同组堆栈，外围天空用参照单张 |

### 实拍记录

一次手持拍摄中，443 mm 组的月盘直径约 858 像素，圆心在画面中横向移动了约 610 像素。两段连拍分开处理，得到以下结果。

| 焦距 | 曝光 | 入选帧 / 总帧 | 单张 → 未锐化堆栈的背景高频波动 |
| --- | --- | --- | --- |
| 443 mm | f/6.3 · 1/1000 s · ISO 1600 | 7 / 13 | 1.00 → 0.42 |
| 500 mm | f/6.7 · 1/800 s · ISO 12800 | 15 / 20 | 7.16 → 2.03 |

这个指标取自月盘半径 1.12 至 1.30 倍处的天空环带，按 0–255 亮度标度计算高通残差的中位绝对偏差，再乘 1.4826。数值降低通常意味着背景颗粒减少。云纹和重采样也会影响它，不能据此推断月面分辨率提高了多少。

## 调参

| 参数 | 什么时候用 |
| --- | --- |
| `--dry-run` | 只检查文件与 EXIF，不调用 darktable，也不创建结果目录 |
| `--cutoff 0.90` | 只想保留细节更清楚的帧。默认 0.82，ISO ≥ 6400 时默认 0.70。它是相对分数阈值，不代表保留 90% 的照片 |
| `--strength 0.75` | 月缘出现亮边或颗粒太明显时调低。范围 0 至 2，默认 1，只控制细节增强。设为 0 仍会调色 |
| `--cache .\Moon_cache` | 多次调参时复用显影 TIFF。省略时每组完成后清理临时文件 |
| `--no-portrait` | 只需要月面堆栈和方形成片时，跳过竖幅合成 |
| `--darktable "C:\Program Files\darktable\bin\darktable-cli.exe"` | 找不到 darktable-cli 或需要指定版本时使用 |

按上面的存储卡示例跑完后，可以复用同一个缓存，换一个输出目录试更柔和的版本。

```powershell
uv run --python 3.13 --script moon_stack.py --input "E:\DCIM\100MSDCF" --groups "100-112" --cache .\Moon_cache --strength 0.75 --out .\Moon_results_soft
```

## 处理过程与适用范围

1. darktable-cli 将副本显影成 16 位 sRGB TIFF。脚本在绿色通道检测月盘，沿不同方向测量实际月缘。
2. 先用月面纹理粗配准，再匹配重叠区域，估计平移、旋转、轻微缩放和局部偏移。最后参考多帧观测到的月缘微调。
3. 用其余帧中也能观测到的纹理给每帧评分，减少把高 ISO 噪点当作细节的机会。`relative_detail` 最高为 1，`weight` 为 0 表示未参与堆栈。若通过细节和残差筛选的帧少于 3 张，脚本会补入综合评分靠前的帧并提示检查。
4. 对显影后的 sRGB 去除传递曲线，归一化亮度后做加权平均。入选至少 5 帧时，额外降低异常像素的权重。保留未锐化结果后，再进行亮度通道 Richardson–Lucy 反卷积、多尺度局部对比度增强和调色。

脚本针对暗背景、接近满月的完整亮月盘设计，检测半径约为 90 至 1150 像素。月盘周围要留出天空。弯月、局部特写、严重遮挡和过曝都可能让配准失败。手持造成的帧间位移通常可校正，单帧曝光期间的拖影或失焦仍会损失细节。

**磁盘占用**取决于原片尺寸和每组张数。约 3300 万像素的一张未压缩 RGB TIFF 占 189 MiB。上面的 33 张实拍保留全部缓存约需 6.1 GiB，运行时还要为原片副本和输出留空间。长连拍可按编号拆成几组。

## 运行测试

测试使用程序生成的纹理圆盘和随机噪声，覆盖文件分组、输入保护、亚像素位移、配准降噪及 TIFF 输出，无需相机原片或 darktable。

```powershell
uv run --isolated --python 3.13 --with-requirements moon_stack.py python -m unittest discover -s tests -v
```
