# Hardware Intelligence Layer
BUILD ?= ../build
CC ?= xcrun clang
CFLAGS = -O2 -g -std=c11 -Wall -Wno-unused-parameter -mcpu=apple-m4

all: $(BUILD)/hwprobe

$(BUILD)/hwprobe: hwprobe.c
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) -o $@ $<

profile: $(BUILD)/hwprobe
	$(BUILD)/hwprobe --out ../hardware-profile.json

clean:
	rm -f $(BUILD)/hwprobe
