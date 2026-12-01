/* Exercise the parallel STL concurrency hint and unchanged threadpool callbacks. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

static void CALLBACK count_work(PTP_CALLBACK_INSTANCE instance, void *data, PTP_WORK work)
{
    (void)instance;
    (void)work;
    InterlockedIncrement((LONG *)data);
}

int main(int argc, char **argv)
{
    typedef unsigned int (WINAPI *thread_hint)(void);
    typedef PTP_WORK (WINAPI *make_work)(PTP_WORK_CALLBACK, void *, PTP_CALLBACK_ENVIRON);
    typedef void (WINAPI *submit_work)(PTP_WORK, size_t);
    typedef void (WINAPI *wait_work)(PTP_WORK, BOOL);
    typedef void (WINAPI *close_work)(PTP_WORK);
    HMODULE stl = LoadLibraryW(L"msvcp140_atomic_wait.dll");
    if (argc != 2 || !stl) return 2;
    unsigned int expected = strtoul(argv[1], NULL, 10);
    thread_hint hint = (thread_hint)(void *)GetProcAddress(stl, "__std_parallel_algorithms_hw_threads");
    make_work create = (make_work)(void *)GetProcAddress(stl, "__std_create_threadpool_work");
    submit_work submit = (submit_work)(void *)GetProcAddress(stl, "__std_bulk_submit_threadpool_work");
    wait_work wait = (wait_work)(void *)GetProcAddress(stl, "__std_wait_for_threadpool_work_callbacks");
    close_work close = (close_work)(void *)GetProcAddress(stl, "__std_close_threadpool_work");
    if (!hint || !create || !submit || !wait || !close) return 3;
    LONG seen = 0;
    PTP_WORK work = create(count_work, &seen, NULL);
    if (!work) return 3;
    submit(work, 8);
    wait(work, FALSE);
    close(work);
    const unsigned int actual = hint();
    SYSTEM_INFO system;
    GetNativeSystemInfo(&system);
    printf("stl-budget hint=%u processors=%lu callbacks=%ld\n", actual,
           (unsigned long)system.dwNumberOfProcessors, (long)seen);
    FreeLibrary(stl);
    return seen != 8 || actual != expected || actual > system.dwNumberOfProcessors;
}
