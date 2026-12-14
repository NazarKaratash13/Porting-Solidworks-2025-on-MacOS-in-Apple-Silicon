# Reference kernels: B = Windows x86-64 DLL (input of FEX and of the AOT recompiler), A = native arm64 macOS objects.
MINGW ?= ../../experiments/native-arm64-fex/.local/tools/wmi-toolchain/llvm-mingw-20261117-ucrt-macos-universal/bin
B := ../build
CFLAGS_COMMON := -O2 -fno-math-errno -ffp-contract=off

all: $(B)/x64/kernels.dll $(B)/native/kernels.o

$(B)/x64/kernels.dll: kernels.c
	@mkdir -p $(B)/x64
	$(MINGW)/x86_64-w64-mingw32-clang $(CFLAGS_COMMON) -shared kernels.c -o $@ -Wl,--out-implib,$(B)/x64/libkernels.a

$(B)/native/kernels.o: kernels.c
	@mkdir -p $(B)/native
	xcrun clang $(CFLAGS_COMMON) -mcpu=apple-m4 -c kernels.c -o $@
