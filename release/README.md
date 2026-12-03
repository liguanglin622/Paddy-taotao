# 桃桃 1.0.0 预编译固件

| 文件 | 说明 |
|---|---|
| `TAOTAOAI-1.0.0.bin` | 单应用固件，烧到 `0x10000` |
| `TAOTAOAI-1.0.0.bin.sha256` | SHA256 |

## 烧录（已装好平台引导层的设备）

```bash
python3 -m esptool --chip esp32s3 -p /dev/cu.usbmodem1101 -b 460800 \
  --before default_reset --after hard_reset write_flash \
  0x10000 TAOTAOAI-1.0.0.bin
```

首次/引导层缺失时用完整烧录：

```bash
python3 -m esptool --chip esp32s3 -p /dev/cu.usbmodem1101 -b 460800 \
  write_flash 0x0 ../platform/prebuilt/bootloader.bin \
             0x8000 ../platform/prebuilt/partition-table.bin \
             0x10000 TAOTAOAI-1.0.0.bin
```

烧录前把后端地址改到 `main/Kconfig.projbuild` 或 `idf.py menuconfig` 里，
默认是 `http://192.168.9.126:8000`。
