# screenrecord (HONOR TNY-AL00 fallback)

HONOR TNY-AL00（EMUI 12 / Android 10，arm64-v8a）的系统里没有 `/system/bin/screenrecord`，
框架的录屏能力探测会返回 UNSUPPORTED。这里放一份 AOSP `screenrecord` 二进制作为该机型的兜底：

- 来源：`4ef46103`（Redmi Note 7，Android 10 / API 29，arm64-v8a）的 `/system/bin/screenrecord`
- 大小：123432 字节
- SHA256：`15f660b2b59c0a2e7cdbce2c88c3ecd6f84df69e4702b05d25228ca049f06f0b`
- 许可：AOSP（Apache License 2.0）

框架仅在本机型（`ro.product.model == TNY-AL00`）且没有系统 screenrecord 时使用它：
`adb push tools/screenrecord_android10_arm64/screenrecord /data/local/tmp/screenrecord` + `chmod 755`。
其他机型、其他模块的行为不变。
