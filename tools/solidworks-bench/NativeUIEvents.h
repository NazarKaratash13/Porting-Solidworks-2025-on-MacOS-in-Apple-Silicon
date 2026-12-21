#pragma once

struct scan_event { DWORD event; HWND window; LONG object, child; DWORD time; };
static struct scan_event ui_events[1024];
static unsigned ui_event_count, ui_event_dropped;

static void CALLBACK record_ui_event(HWINEVENTHOOK hook, DWORD event, HWND window,
                                    LONG object, LONG child, DWORD thread, DWORD time)
{
    (void)hook; (void)thread;
    if (ui_event_count == ARRAYSIZE(ui_events)) { ++ui_event_dropped; return; }
    ui_events[ui_event_count++] = (struct scan_event){event, window, object, child, time};
}

static int scan_ui_events(IDispatch *app, const WCHAR *milliseconds)
{
    WCHAR *end = NULL;
    const unsigned long duration = wcstoul(milliseconds, &end, 10);
    if (end == milliseconds || *end || duration < 100 || duration > 10000)
        return live_error("WinEvent capture expects a duration from 100 to 10000 milliseconds", E_INVALIDARG);
    const HWND frame = com_frame_window(app);
    DWORD process = 0;
    if (frame) GetWindowThreadProcessId(frame, &process);
    if (!process) return live_error("SOLIDWORKS frame unavailable for WinEvent capture", E_FAIL);
    ui_event_count = ui_event_dropped = 0;
    HWINEVENTHOOK hook = SetWinEventHook(EVENT_MIN, EVENT_MAX, NULL, record_ui_event, process, 0,
                                        WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS);
    UINT_PTR timer = hook ? SetTimer(NULL, 0, duration, NULL) : 0;
    if (!timer)
    {
        DWORD error = GetLastError();
        if (hook) UnhookWinEvent(hook);
        return live_error("WinEvent capture could not start", HRESULT_FROM_WIN32(error));
    }
    MSG message;
    int received;
    while ((received = GetMessageW(&message, NULL, 0, 0)) > 0)
    {
        if (message.message == WM_TIMER && message.wParam == timer) break;
        DispatchMessageW(&message);
    }
    KillTimer(NULL, timer);
    UnhookWinEvent(hook);
    if (received <= 0)
    {
        if (!received) PostQuitMessage((int)message.wParam);
        return live_error("WinEvent message loop was interrupted", E_FAIL);
    }

    printf(LIVE_FRAME "{\"ok\":true,\"process\":%lu,\"duration_ms\":%lu,\"dropped\":%u,\"events\":[",
           process, duration, ui_event_dropped);
    for (unsigned i = 0; i < ui_event_count; ++i)
    {
        struct scan_event event = ui_events[i];
        printf("%s{\"event\":%lu,\"hwnd\":\"%p\",\"object\":%ld,\"child\":%ld,\"timestamp\":%lu}",
               i ? "," : "", event.event, event.window, event.object, event.child, event.time);
    }
    fputs("]}", stdout);
    return 0;
}
