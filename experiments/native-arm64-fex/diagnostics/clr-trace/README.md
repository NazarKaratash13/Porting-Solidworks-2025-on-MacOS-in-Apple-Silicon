# CLR exception trace

A drop-in diagnostic build of `shutdown-compat`: the same profiler CLSID and the same WindowsBase
shutdown fix, plus a line on stderr for every managed exception SOLIDWORKS throws, with its type,
message and managed call stack:

```
clr-exception: thread 44 System.UriFormatException: Invalid URI: The format of the URI could not be determined.
clr-exception:   at System.dll!System.Uri.CreateThis
clr-exception:   at PresentationCore.dll!MS.Internal.FontCache.Util.CombineUriWithFaceIndex
...
```

Use it when SOLIDWORKS shows "has encountered a problem" and the crash dump only says
`0xE0434352` (a managed exception): build it, point `shutdown_helper` in a copy of the config at it,
update `shutdown_helper_sha256`, launch with `--config` and reproduce. The trace lands in the launcher
log. Do not ship it: it slows down code that throws a lot.

```sh
./build.sh path/to/clr/headers ClrTraceProfiler.dll
```
