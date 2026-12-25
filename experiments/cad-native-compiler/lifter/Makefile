# macOS: Homebrew LLVM 22. Linux (cloud checks, no Mac needed): make LLVM_CONFIG=<llvm 22>/bin/llvm-config CXX=<its clang++>
UNAME := $(shell uname -s)
ifeq ($(UNAME),Darwin)
LLVM_CONFIG ?= /opt/homebrew/opt/llvm/bin/llvm-config
CXX := xcrun clang++
else
LLVM_CONFIG ?= llvm-config
endif
CXXFLAGS := -std=c++17 -O1 -g $(shell $(LLVM_CONFIG) --cxxflags | sed 's/-fno-exceptions//; s/-std=c++[0-9]*//')
LDFLAGS := $(shell $(LLVM_CONFIG) --ldflags) -lLLVM-22 -Wl,-rpath,$(shell $(LLVM_CONFIG) --libdir)
B := ../build

all: $(B)/cnc-lift $(B)/cnc-dump

$(B)/cnc-lift: main.cpp lift.cpp decode.cpp pe.cpp lift.h decode.h pe.h ../runtime/cnc_state.h
	@mkdir -p $(B)
	$(CXX) $(CXXFLAGS) main.cpp lift.cpp decode.cpp pe.cpp -o $@ $(LDFLAGS)

$(B)/cnc-dump: dump.cpp decode.cpp pe.cpp decode.h pe.h
	@mkdir -p $(B)
	$(CXX) $(CXXFLAGS) dump.cpp decode.cpp pe.cpp -o $@ $(LDFLAGS)
