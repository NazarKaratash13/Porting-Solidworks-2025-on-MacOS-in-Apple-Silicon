#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>

int main(void)
{
    HWND window = CreateWindowExW(0, L"STATIC", L"WGL lifetime", WS_OVERLAPPEDWINDOW,
                                  0, 0, 200, 200, NULL, NULL, NULL, NULL);
    if (!window) return 2;
    HDC dc = GetDC(window);
    PIXELFORMATDESCRIPTOR descriptor = {
        .nSize = sizeof(descriptor), .nVersion = 1,
        .dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL,
        .iPixelType = PFD_TYPE_RGBA, .cColorBits = 24, .cDepthBits = 24,
    };
    int format = dc ? ChoosePixelFormat(dc, &descriptor) : 0;
    int result = 3;
    HGLRC first = NULL, sibling = NULL, next = NULL;
    if (!format || !SetPixelFormat(dc, format, &descriptor)) goto done;
    first = wglCreateContext(dc);
    sibling = wglCreateContext(dc);
    if (!first || !sibling || !wglShareLists(first, sibling) || !wglMakeCurrent(dc, first)) goto done;
    GLuint list = glGenLists(1);
    if (!list) goto done;
    glNewList(list, GL_COMPILE);
    glClear(GL_COLOR_BUFFER_BIT);
    glEndList();
    if (!glIsList(list) || glGetError() != GL_NO_ERROR || !wglMakeCurrent(dc, sibling) ||
        !wglDeleteContext(first)) goto done;
    first = NULL;
    if (!glIsList(list)) goto done;
    puts("A live sibling preserves the list.");
    if (!wglMakeCurrent(NULL, NULL) || !wglDeleteContext(sibling)) goto done;
    sibling = NULL;

    next = wglCreateContext(dc);
    if (!next || !wglMakeCurrent(dc, next)) goto done;
    if (glIsList(list)) {
        puts("A fresh group still sees the previous group's list.");
        result = 4;
    } else {
        puts("A fresh group starts with no display lists.");
        result = 0;
    }

done:
    wglMakeCurrent(NULL, NULL);
    if (next) wglDeleteContext(next);
    if (sibling) wglDeleteContext(sibling);
    if (first) wglDeleteContext(first);
    if (dc) ReleaseDC(window, dc);
    DestroyWindow(window);
    return result;
}
