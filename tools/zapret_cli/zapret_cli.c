/* zapret-cli.exe: gives one command to the running Zapret.exe and prints the answer.
 *
 * It only carries words. The commands, their texts and their JSON are in the program (src/cli/), so this file changes only when
 * the protocol does (src/cli/protocol.py). It exists because Zapret.exe is a window program: a console does not wait for it and
 * cannot read its answer. Build: scripts/build_cli_client.sh.
 *
 * Request: length (4 bytes, little endian), then the words in UTF-8, each ended by a zero byte.
 * Answer:  exit code (4 bytes), length (4 bytes), text in UTF-8.
 */
#ifndef UNICODE
#define UNICODE
#endif
#include <windows.h>
#include <stdlib.h>
#include <string.h>

#define PIPE_NAME L"\\\\.\\pipe\\ZapretGUI_Commands"
#define MAX_REQUEST (64u * 1024u)
#define MAX_REPLY (16u * 1024u * 1024u)
#define BUSY_WAIT_MS 5000u

#define EXIT_FAILED 1
#define EXIT_USAGE 2
#define EXIT_NOT_RUNNING 3

/* A console gets wide characters (right in any code page); a file or a pipe gets UTF-8 as it is. */
static void print_utf8(DWORD stream, const char *text, DWORD size)
{
    HANDLE out = GetStdHandle(stream);
    DWORD mode, done;

    if (!out || out == INVALID_HANDLE_VALUE || !size)
        return;
    if (GetConsoleMode(out, &mode)) {
        int count = MultiByteToWideChar(CP_UTF8, 0, text, (int)size, NULL, 0);
        wchar_t *wide = count > 0 ? malloc((size_t)count * sizeof(wchar_t)) : NULL;
        int at = 0;
        if (!wide)
            return;
        MultiByteToWideChar(CP_UTF8, 0, text, (int)size, wide, count);
        while (at < count) {
            DWORD part = count - at > 8192 ? 8192 : (DWORD)(count - at);
            if (!WriteConsoleW(out, wide + at, part, &done, NULL) || !done)
                break;
            at += (int)done;
        }
        free(wide);
        return;
    }
    while (size) {
        if (!WriteFile(out, text, size, &done, NULL) || !done)
            return;
        text += done;
        size -= done;
    }
}

static int fail(int code, const char *text)
{
    print_utf8(STD_ERROR_HANDLE, text, (DWORD)strlen(text));
    return code;
}

static BOOL read_all(HANDLE pipe, void *buffer, DWORD size)
{
    char *at = buffer;
    DWORD got;

    while (size) {
        if (!ReadFile(pipe, at, size, &got, NULL) || !got)
            return FALSE;
        at += got;
        size -= got;
    }
    return TRUE;
}

static BOOL write_all(HANDLE pipe, const void *buffer, DWORD size)
{
    const char *at = buffer;
    DWORD done;

    while (size) {
        if (!WriteFile(pipe, at, size, &done, NULL) || !done)
            return FALSE;
        at += done;
        size -= done;
    }
    return TRUE;
}

static HANDLE open_pipe(void)
{
    ULONGLONG until = GetTickCount64() + BUSY_WAIT_MS;

    for (;;) {
        /* identification only: the program may see who asks, never act in his name */
        HANDLE pipe = CreateFileW(PIPE_NAME, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING,
                                  SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, NULL);
        if (pipe != INVALID_HANDLE_VALUE || GetLastError() != ERROR_PIPE_BUSY || GetTickCount64() >= until)
            return pipe;
        if (!WaitNamedPipeW(PIPE_NAME, 1000))
            Sleep(50);
    }
}

int wmain(int argc, wchar_t **argv)
{
    char *request = malloc(4 + MAX_REQUEST), *reply;
    DWORD size = 0, head[2];
    HANDLE pipe;
    int i;

    if (!request)
        return fail(EXIT_FAILED, "Не хватает памяти.\r\n");
    for (i = 1; i < argc; i++) {
        /* -1: with the ending zero, which separates the words */
        int room = (int)(MAX_REQUEST - size);
        int count = room > 0 ? WideCharToMultiByte(CP_UTF8, 0, argv[i], -1, request + 4 + size, room, NULL, NULL) : 0;
        if (count <= 0)
            return fail(EXIT_USAGE, "Слишком длинная команда.\r\n");
        size += (DWORD)count;
    }
    memcpy(request, &size, 4);

    pipe = open_pipe();
    if (pipe == INVALID_HANDLE_VALUE) {
        if (GetLastError() == ERROR_ACCESS_DENIED)
            return fail(EXIT_NOT_RUNNING, "Нет доступа: запустите консоль от имени администратора.\r\n");
        return fail(EXIT_NOT_RUNNING, "Zapret не запущен (или его версия ещё не умеет команды).\r\n");
    }
    if (!write_all(pipe, request, 4 + size) || !read_all(pipe, head, sizeof(head)) || head[1] > MAX_REPLY)
        return fail(EXIT_FAILED, "Программа не ответила: возможно, она закрылась.\r\n");
    reply = malloc(head[1] + 2u);
    if (!reply || !read_all(pipe, reply, head[1]))
        return fail(EXIT_FAILED, "Ответ программы оборвался.\r\n");
    CloseHandle(pipe);
    reply[head[1]] = '\n';
    print_utf8(STD_OUTPUT_HANDLE, reply, head[1] + 1);
    return (int)head[0];
}
