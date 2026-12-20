# Go 计算核心

正式运行仅加载 jxc_new/native 内与当前平台和 manifest.json 摘要匹配的库。源代码在此目录。Go 标准库实现十位定点、购销行与折扣、SQLite 数值函数、聚合和工作表编码。engine.c 负责与 SQLite 的 ABI 衔接。native/compare 为两种语言的独立实验，不参与发布构建。

## 构建与验证

在项目根目录运行。构建环境为 Go 1.27.5、GCC 14.2、Windows 交叉工具链 MinGW-w64，目标为 amd64 且 GOAMD64=v1。构建时需使用真正的 Go 工具链和 cgo。SQLite 的公开头文件已附在 native/include，不额外链接第二套 SQLite。无 Go 第三方依赖。

```sh
python tools/build_native.py --target linux
python tools/build_native.py --target windows
(cd native/go && CGO_ENABLED=1 go test ./... && CGO_ENABLED=1 go test -race ./... && CGO_ENABLED=1 go vet ./...)
python native/verify_engine.py --cases 50000
python tools/benchmark_core.py
```

Linux 使用 gcc 构建本机库，使用 x86_64-w64-mingw32-gcc 交叉构建 Windows 版本，两套工具链齐备时可选 --target both。原生 Windows 使用带 gcc 的 MinGW-w64。可用 PSI_CC_LINUX 和 PSI_CC_WINDOWS 指定 C 编译器。构建会替换指定目标及其摘要，需停服并更新版本发布校验清单。编译器及依赖声明见 [notices](../notices/)。

Linux 包内库需要 glibc 2.34 或兼容环境。Windows 版本面向 Windows 10/11 x64 和 64 位 Python，要求系统支持 ProcessPrng。实际运行测试在 Linux x86-64 完成，Windows 只完成交叉编译、PE 导入与导出检查。其它平台或缺少扩展加载能力时保留 Python 实现。摘要用于检出文件损坏，不能代替发布者签名。

## 运行时约定

- Python 按固定路径载入库并保持引用。SQLite 扩展只在新建连接的注册阶段开放加载，注册后关闭扩展加载能力。不要用其它共享库覆盖目录。
- 每次调用只同步借用输入缓冲。购销计算把结果写入独立输出区，整单计算成功才采用。Excel 行编码返回 C 分配的内存，调用方必须用 psi_sheet_free 释放。旧值无法走定点路径时交回原有十进制处理。
- 兼容开关 JXC_NATIVE=0 关闭全部原生模块。JXC_NATIVE=required 适用于本机验证。生产默认 auto。更改后要重启服务。
