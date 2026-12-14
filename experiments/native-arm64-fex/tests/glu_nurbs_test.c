/* glu32 NURBS test for the SOLIDWORKS ARM64 port (x86-64 guest program).
 *
 * Runs under Wine + FEX with CADMetalGL as opengl32.  Every check draws with GLU into the back
 * buffer of a real window and compares it with a reference drawn by the same GL from points
 * evaluated here exactly (de Boor in double precision), so the rasteriser is the same and
 * only GLU's evaluation and sampling are measured.
 *
 *   glu_nurbs_test.exe [outdir]       writes PPM pictures and prints one line per check:
 *   CHECK <name> PASS|FAIL key=value ...
 *   exit code = number of failed checks
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <GL/gl.h>
#include <GL/glu.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* GLU 1.3 names (MinGW's glu.h is the Microsoft 1.2 header). */
#ifndef GLU_NURBS_MODE
#define GLU_NURBS_MODE 100160
#define GLU_NURBS_TESSELLATOR 100161
#define GLU_NURBS_RENDERER 100162
#define GLU_NURBS_BEGIN 100164
#define GLU_NURBS_VERTEX 100165
#define GLU_NURBS_NORMAL 100166
#define GLU_NURBS_COLOR 100167
#define GLU_NURBS_TEXTURE_COORD 100168
#define GLU_NURBS_END 100169
#endif
#ifndef GLU_SAMPLING_METHOD
#define GLU_SAMPLING_METHOD 100205
#define GLU_U_STEP 100206
#define GLU_V_STEP 100207
#endif
#ifndef GLU_PATH_LENGTH
#define GLU_PATH_LENGTH 100215
#define GLU_PARAMETRIC_ERROR 100216
#define GLU_DOMAIN_DISTANCE 100217
#endif
#ifndef GLU_PARAMETRIC_TOLERANCE
#define GLU_PARAMETRIC_TOLERANCE 100202
#endif

#define W 512
#define H 512
#define MAXCP 64

static HWND window;
static HDC dc;
static const char *outdir = ".";
static int failures, checks;
static unsigned char pixels_a[W * H * 4], pixels_b[W * H * 4];

/* ---------- exact NURBS evaluation (double, homogeneous) ---------- */

typedef struct {
    int order, count, dim;           /* dim 3: x y z, 4: homogeneous x y z w */
    double knots[MAXCP + 32];
    double cp[MAXCP][4];
} curve_t;

static int span(const curve_t *c, double u)
{
    int n = c->count - 1, p = c->order - 1;
    if (u >= c->knots[n + 1]) return n;
    for (int i = p; i <= n; i++) if (u >= c->knots[i] && u < c->knots[i + 1]) return i;
    return p;
}

static void deboor(const curve_t *c, double u, double out[4])
{
    int p = c->order - 1, k = span(c, u);
    double d[32][4];
    for (int j = 0; j <= p; j++) {
        for (int m = 0; m < 4; m++) d[j][m] = c->cp[j + k - p][m];
        if (c->dim == 3) d[j][3] = 1.0;
    }
    for (int r = 1; r <= p; r++)
        for (int j = p; j >= r; j--) {
            double den = c->knots[j + 1 + k - r] - c->knots[j + k - p];
            double a = den == 0 ? 0 : (u - c->knots[j + k - p]) / den;
            for (int m = 0; m < 4; m++) d[j][m] = (1 - a) * d[j - 1][m] + a * d[j][m];
        }
    for (int m = 0; m < 4; m++) out[m] = d[p][m];
}

static void point(const curve_t *c, double u, double out[3])
{
    double h[4];
    deboor(c, u, h);
    for (int m = 0; m < 3; m++) out[m] = h[m] / h[3];
}

static double first_knot(const curve_t *c) { return c->knots[c->order - 1]; }
static double last_knot(const curve_t *c) { return c->knots[c->count]; }

static void to_float(const curve_t *c, GLfloat *knots, GLfloat *cp, int stride)
{
    for (int i = 0; i < c->count + c->order; i++) knots[i] = (GLfloat)c->knots[i];
    for (int i = 0; i < c->count; i++)
        for (int m = 0; m < c->dim; m++) cp[i * stride + m] = (GLfloat)c->cp[i][m];
}

static void clamped_uniform(curve_t *c)
{
    int n = c->count, k = c->order, m = n + k, inner = n - k + 1;
    for (int i = 0; i < m; i++)
        c->knots[i] = i < k ? 0 : i >= n ? inner : i - k + 1;
}

/* A cubic through a sine wave, like an Equation Driven Curve y = 0.35*sin(x) after SOLIDWORKS
   turns it into a spline. */
static void make_wave(curve_t *c, int order, int count)
{
    memset(c, 0, sizeof(*c));
    c->order = order; c->count = count; c->dim = 3;
    for (int i = 0; i < count; i++) {
        double t = (double)i / (count - 1);
        c->cp[i][0] = 40 + 430 * t;
        c->cp[i][1] = 256 + 170 * sin(t * 4 * M_PI) * (0.6 + 0.4 * t);
        c->cp[i][2] = 0;
    }
    clamped_uniform(c);
}

/* The exact circle as a rational quadratic: 9 homogeneous points. */
static void make_circle(curve_t *c, double cx, double cy, double r)
{
    static const double k[12] = {0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 4};
    static const double dir[9][2] = {{1, 0}, {1, 1}, {0, 1}, {-1, 1}, {-1, 0}, {-1, -1}, {0, -1}, {1, -1}, {1, 0}};
    memset(c, 0, sizeof(*c));
    c->order = 3; c->count = 9; c->dim = 4;
    memcpy(c->knots, k, sizeof(k));
    for (int i = 0; i < 9; i++) {
        double w = (i & 1) ? sqrt(0.5) : 1.0;
        c->cp[i][0] = (cx + r * dir[i][0]) * w;
        c->cp[i][1] = (cy + r * dir[i][1]) * w;
        c->cp[i][2] = 0;
        c->cp[i][3] = w;
    }
}

/* ---------- GL helpers ---------- */

static void pump(void)
{
    MSG msg;
    while (PeekMessageA(&msg, NULL, 0, 0, PM_REMOVE)) { TranslateMessage(&msg); DispatchMessageA(&msg); }
}

static LRESULT CALLBACK proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    return DefWindowProcA(hwnd, msg, wp, lp);
}

static int create_gl(void)
{
    WNDCLASSA wc = {CS_OWNDC, proc, 0, 0, GetModuleHandleA(NULL), NULL, LoadCursor(NULL, IDC_ARROW), NULL, NULL, "GluNurbsTest"};
    RegisterClassA(&wc);
    RECT r = {0, 0, W, H};
    AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
    window = CreateWindowA("GluNurbsTest", "glu32 NURBS test", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 40, 40,
                           r.right - r.left, r.bottom - r.top, NULL, NULL, wc.hInstance, NULL);
    dc = GetDC(window);
    PIXELFORMATDESCRIPTOR pfd = {sizeof(pfd), 1, PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER,
                                 PFD_TYPE_RGBA, 32};
    pfd.cDepthBits = 24;
    int format = ChoosePixelFormat(dc, &pfd);
    if (!format || !SetPixelFormat(dc, format, &pfd)) return 0;
    HGLRC rc = wglCreateContext(dc);
    if (!rc || !wglMakeCurrent(dc, rc)) return 0;
    pump();
    return 1;
}

static void setup_2d(void)
{
    glViewport(0, 0, W, H);
    glMatrixMode(GL_PROJECTION); glLoadIdentity(); glOrtho(0, W, 0, H, -1000, 1000);   /* the test patch rises to z ~ 90 */
    glMatrixMode(GL_MODELVIEW); glLoadIdentity();
    glDisable(GL_LIGHTING); glDisable(GL_DEPTH_TEST); glDisable(GL_TEXTURE_1D); glDisable(GL_TEXTURE_2D);
    glDisable(GL_AUTO_NORMAL);
    glClearColor(0, 0, 0, 1);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    glColor3f(1, 1, 1);
    glLineWidth(1);
}

static void grab(unsigned char *dest)
{
    glFinish();
    glReadBuffer(GL_BACK);
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, dest);
    SwapBuffers(dc);
    pump();
}

static void save(const char *name, const unsigned char *img)
{
    char path[MAX_PATH];
    snprintf(path, sizeof(path), "%s\\%s.ppm", outdir, name);
    FILE *f = fopen(path, "wb");
    if (!f) return;
    fprintf(f, "P6\n%d %d\n255\n", W, H);
    for (int y = H - 1; y >= 0; y--)
        for (int x = 0; x < W; x++) fwrite(img + (y * W + x) * 4, 1, 3, f);
    fclose(f);
}

static int lit(const unsigned char *img, int x, int y)
{
    const unsigned char *p = img + (y * W + x) * 4;
    return p[0] > 100 || p[1] > 100 || p[2] > 100;
}

/* Largest distance (pixels) from a lit pixel of `a` to the nearest lit pixel of `b`, searched
   up to `limit`; returns limit + 1 for farther pixels.  Also counts lit pixels of `a`. */
static double directed(const unsigned char *a, const unsigned char *b, int limit, int *count, double *p99)
{
    static unsigned short hist[64];
    double worst = 0;
    int n = 0;
    memset(hist, 0, sizeof(hist));
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            if (!lit(a, x, y)) continue;
            n++;
            double best = limit + 1;
            for (int dy = -limit; dy <= limit; dy++)
                for (int dx = -limit; dx <= limit; dx++) {
                    int xx = x + dx, yy = y + dy;
                    if (xx < 0 || yy < 0 || xx >= W || yy >= H || !lit(b, xx, yy)) continue;
                    double d = sqrt(dx * dx + dy * dy);
                    if (d < best) best = d;
                }
            if (best > worst) worst = best;
            int bin = (int)(best * 2);
            hist[bin > 63 ? 63 : bin]++;
        }
    *count = n;
    int need = (int)(n * 0.99), acc = 0;
    *p99 = 0;
    for (int i = 0; i < 64; i++) { acc += hist[i]; if (acc >= need) { *p99 = i / 2.0; break; } }
    return worst;
}

static void report(const char *name, int pass, const char *fmt, ...)
{
    va_list ap;
    checks++;
    if (!pass) failures++;
    printf("CHECK %s %s ", name, pass ? "PASS" : "FAIL");
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
    fflush(stdout);
}

/* Compare picture a (GLU) with b (reference): both directions within `tol` pixels. */
static void compare_lines(const char *name, double tol)
{
    int na, nb;
    double pa, pb;
    double ab = directed(pixels_a, pixels_b, 12, &na, &pa);
    double ba = directed(pixels_b, pixels_a, 12, &nb, &pb);
    char file[64];
    snprintf(file, sizeof(file), "%s-glu", name); save(file, pixels_a);
    snprintf(file, sizeof(file), "%s-ref", name); save(file, pixels_b);
    report(name, na > 50 && nb > 50 && ab <= tol && ba <= tol,
           "glu_px=%d ref_px=%d glu_to_ref_max=%.2f p99=%.1f ref_to_glu_max=%.2f p99=%.1f tol=%.1f",
           na, nb, ab, pa, ba, pb, tol);
}

/* Filled pictures: count pixels that differ in coverage, and those farther than 3 px from a
   reference edge (sampling tolerance 2 px + 1 px of rasterisation). */
static void compare_fill(const char *name, double max_fraction)
{
    int differ = 0, inner = 0, covered = 0;
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            int a = lit(pixels_a, x, y), b = lit(pixels_b, x, y);
            covered += b;
            if (a == b) continue;
            differ++;
            int edge = 0;
            for (int dy = -3; dy <= 3 && !edge; dy++)
                for (int dx = -3; dx <= 3; dx++) {
                    int xx = x + dx, yy = y + dy;
                    if (xx >= 0 && yy >= 0 && xx < W && yy < H && lit(pixels_b, xx, yy) != b) { edge = 1; break; }
                }
            if (!edge) inner++;
        }
    char file[64];
    snprintf(file, sizeof(file), "%s-glu", name); save(file, pixels_a);
    snprintf(file, sizeof(file), "%s-ref", name); save(file, pixels_b);
    double fraction = covered ? (double)differ / covered : 1;
    report(name, covered > 1000 && fraction <= max_fraction && inner <= covered / 2000,
           "covered=%d differ=%d fraction=%.4f off_edge=%d", covered, differ, fraction, inner);
}

static void reference_curve(const curve_t *c, int samples)
{
    double a = first_knot(c), b = last_knot(c), p[3];
    glBegin(GL_LINE_STRIP);
    for (int i = 0; i <= samples; i++) {
        point(c, a + (b - a) * i / samples, p);
        glVertex3d(p[0], p[1], p[2]);
    }
    glEnd();
}

static GLenum vertex_type(const curve_t *c) { return c->dim == 4 ? GL_MAP1_VERTEX_4 : GL_MAP1_VERTEX_3; }

static void CALLBACK nurbs_error(GLenum code);
static GLenum last_error, first_error;
static int error_count;
static void CALLBACK nurbs_error(GLenum code)
{
    if (!error_count++) first_error = code;
    last_error = code;
}

/* SOLIDWORKS' own sequence (sldrgl4u.dll): new, tolerance 5, begin, curve, end, delete. */
static void glu_curve(const curve_t *c, float tolerance, GLenum display)
{
    GLfloat knots[MAXCP + 32], cp[MAXCP * 4];
    to_float(c, knots, cp, c->dim);
    GLUnurbs *n = gluNewNurbsRenderer();
    if (!n) { report("new-renderer", 0, "gluNewNurbsRenderer returned NULL"); return; }
    gluNurbsCallback(n, GLU_ERROR, (void (CALLBACK *)(void))nurbs_error);
    gluNurbsProperty(n, GLU_SAMPLING_TOLERANCE, tolerance);
    if (display) gluNurbsProperty(n, GLU_DISPLAY_MODE, (GLfloat)display);
    gluBeginCurve(n);
    gluNurbsCurve(n, c->count + c->order, knots, c->dim, cp, c->order, vertex_type(c));
    gluEndCurve(n);
    gluDeleteNurbsRenderer(n);
}

/* ---------- checks ---------- */

static void check_curve(const char *name, const curve_t *c, float tolerance, GLenum display)
{
    setup_2d();
    last_error = 0;
    glu_curve(c, tolerance, display);
    GLenum gl_error = glGetError();
    grab(pixels_a);
    setup_2d();
    reference_curve(c, 8192);
    grab(pixels_b);
    if (last_error || gl_error) report(name, 0, "glu_error=%u gl_error=0x%x", last_error, gl_error);
    else compare_lines(name, tolerance + 1.5);
}

static void check_display_list(void)
{
    curve_t c;
    make_wave(&c, 4, 14);
    setup_2d();
    GLuint list = glGenLists(1);
    glNewList(list, GL_COMPILE);
    glu_curve(&c, 1.0f, 0);
    glEndList();
    glClear(GL_COLOR_BUFFER_BIT);
    glCallList(list);
    grab(pixels_a);
    glDeleteLists(list, 1);
    setup_2d();
    reference_curve(&c, 8192);
    grab(pixels_b);
    compare_lines("curve-display-list", 2.5);
}

/* sldrgl4u.dll draws patterned sketch lines with a 1D texture whose coordinate is a second
   NURBS curve (GL_MAP1_TEXTURE_COORD_1, stride 1) before the vertex curve. */
static void check_texture_curve(void)
{
    static const GLubyte dash[16] = {255, 255, 255, 255, 255, 255, 255, 255, 0, 0, 0, 0, 0, 0, 0, 0};
    curve_t c, t;
    make_wave(&c, 4, 14);
    t = c;
    t.dim = 3;
    /* texture coordinate: x / 32 so one dash period is 32 pixels along x */
    for (int i = 0; i < c.count; i++) { t.cp[i][0] = c.cp[i][0] / 32.0; t.cp[i][1] = t.cp[i][2] = 0; }
    GLuint tex;
    glGenTextures(1, &tex);
    glBindTexture(GL_TEXTURE_1D, tex);
    glTexParameteri(GL_TEXTURE_1D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_1D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_1D, GL_TEXTURE_WRAP_S, GL_REPEAT);
    glTexImage1D(GL_TEXTURE_1D, 0, GL_LUMINANCE, 16, 0, GL_LUMINANCE, GL_UNSIGNED_BYTE, dash);
    glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_MODULATE);

    GLfloat knots[MAXCP + 32], cp[MAXCP * 4], tc[MAXCP];
    to_float(&c, knots, cp, 3);
    for (int i = 0; i < c.count; i++) tc[i] = (GLfloat)t.cp[i][0];
    setup_2d();
    glEnable(GL_TEXTURE_1D);
    GLUnurbs *n = gluNewNurbsRenderer();
    gluNurbsProperty(n, GLU_SAMPLING_TOLERANCE, 1.0f);
    gluBeginCurve(n);
    gluNurbsCurve(n, c.count + c.order, knots, 1, tc, c.order, GL_MAP1_TEXTURE_COORD_1);
    gluNurbsCurve(n, c.count + c.order, knots, 3, cp, c.order, GL_MAP1_VERTEX_3);
    gluEndCurve(n);
    gluDeleteNurbsRenderer(n);
    grab(pixels_a);

    setup_2d();
    glEnable(GL_TEXTURE_1D);
    double a = first_knot(&c), b = last_knot(&c), p[3], q[3];
    glBegin(GL_LINE_STRIP);
    for (int i = 0; i <= 8192; i++) {
        double u = a + (b - a) * i / 8192;
        point(&t, u, q);
        point(&c, u, p);
        glTexCoord1d(q[0]);
        glVertex3d(p[0], p[1], p[2]);
    }
    glEnd();
    grab(pixels_b);
    glDisable(GL_TEXTURE_1D);
    glDeleteTextures(1, &tex);
    compare_lines("curve-texcoord1-dashes", 2.5);
}

/* The same, set up as sldrgl4u.dll does when GL_LINE_STIPPLE is on: it turns the stipple
   pattern into an RGBA 1D texture whose alpha holds the pattern, disables the stipple, modulates
   and blends with the texture's alpha, and scales and shifts the coordinate with the texture
   matrix.  The texture coordinate curve holds the distance along the curve in model units. */
static void check_texture_curve_sw(void)
{
    GLubyte dash[16][4];
    for (int i = 0; i < 16; i++) { dash[i][0] = dash[i][1] = dash[i][2] = 255; dash[i][3] = (0xF0F0 >> i) & 1 ? 255 : 0; }
    curve_t c, t;
    make_wave(&c, 4, 14);
    t = c;
    t.dim = 3;
    for (int i = 0; i < c.count; i++) { t.cp[i][0] = c.cp[i][0]; t.cp[i][1] = t.cp[i][2] = 0; }
    GLuint tex;
    glGenTextures(1, &tex);
    glBindTexture(GL_TEXTURE_1D, tex);
    glTexParameteri(GL_TEXTURE_1D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_1D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_1D, GL_TEXTURE_WRAP_S, GL_REPEAT);
    glTexImage1D(GL_TEXTURE_1D, 0, GL_RGBA, 16, 0, GL_RGBA, GL_UNSIGNED_BYTE, dash);

    GLfloat knots[MAXCP + 32], cp[MAXCP * 4], tc[MAXCP];
    to_float(&c, knots, cp, 3);
    for (int i = 0; i < c.count; i++) tc[i] = (GLfloat)t.cp[i][0];
    for (int pass = 0; pass < 2; pass++) {
        setup_2d();
        glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_MODULATE);
        glEnable(GL_TEXTURE_1D);
        glEnable(GL_BLEND);
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
        glMatrixMode(GL_TEXTURE);
        glPushMatrix();
        glLoadIdentity();
        glScalef(1.0f / 40, 1.0f / 40, 1.0f / 40);
        glTranslatef(5.0f, 0, 0);
        if (!pass) {
            GLUnurbs *n = gluNewNurbsRenderer();
            gluNurbsProperty(n, GLU_SAMPLING_TOLERANCE, 5.0f);
            gluBeginCurve(n);
            gluNurbsCurve(n, c.count + c.order, knots, 1, tc, c.order, GL_MAP1_TEXTURE_COORD_1);
            gluNurbsCurve(n, c.count + c.order, knots, 3, cp, c.order, GL_MAP1_VERTEX_3);
            gluEndCurve(n);
            gluDeleteNurbsRenderer(n);
        } else {
            double a = first_knot(&c), b = last_knot(&c), p[3], q[3];
            glBegin(GL_LINE_STRIP);
            for (int i = 0; i <= 8192; i++) {
                double u = a + (b - a) * i / 8192;
                point(&t, u, q);
                point(&c, u, p);
                glTexCoord1d(q[0]);
                glVertex3d(p[0], p[1], p[2]);
            }
            glEnd();
        }
        glPopMatrix();
        glMatrixMode(GL_MODELVIEW);
        glDisable(GL_BLEND);
        glDisable(GL_TEXTURE_1D);
        grab(pass ? pixels_b : pixels_a);
    }
    glDeleteTextures(1, &tex);
    compare_lines("curve-texcoord1-sw-stipple", 6.5);
}

/* Tessellator mode (GLU 1.3): vertices come back through x86-64 callbacks; check every one
   lies on the exact curve. */
static double worst_offset;
static int vertices, begins, ends;
static const curve_t *current;
static double cbeg[3], cend[3];

static double distance_to_curve(const curve_t *c, const float *v)
{
    double a = first_knot(c), b = last_knot(c), best = 1e30, p[3], bu = a;
    for (int i = 0; i <= 4000; i++) {
        double u = a + (b - a) * i / 4000;
        point(c, u, p);
        double d = hypot(p[0] - v[0], p[1] - v[1]);
        if (d < best) { best = d; bu = u; }
    }
    double lo = bu - (b - a) / 4000, hi = bu + (b - a) / 4000;
    for (int it = 0; it < 60; it++) {
        double m1 = lo + (hi - lo) / 3, m2 = hi - (hi - lo) / 3, p1[3], p2[3];
        point(c, m1 < a ? a : m1, p1); point(c, m2 > b ? b : m2, p2);
        if (hypot(p1[0] - v[0], p1[1] - v[1]) < hypot(p2[0] - v[0], p2[1] - v[1])) hi = m2; else lo = m1;
    }
    double u = (lo + hi) / 2;
    point(c, u < a ? a : u > b ? b : u, p);
    double d = hypot(p[0] - v[0], p[1] - v[1]);
    return d < best ? d : best;
}

static void CALLBACK tess_begin(GLenum type) { begins++; (void)type; }
static void CALLBACK tess_end(void) { ends++; }
static void CALLBACK tess_vertex(GLfloat *v)
{
    if (!vertices) { cbeg[0] = v[0]; cbeg[1] = v[1]; }
    cend[0] = v[0]; cend[1] = v[1];
    vertices++;
    double d = distance_to_curve(current, v);
    if (d > worst_offset) worst_offset = d;
}

static void check_tessellator(const char *name, const curve_t *c)
{
    GLfloat knots[MAXCP + 32], cp[MAXCP * 4];
    to_float(c, knots, cp, c->dim);
    GLUnurbs *n = gluNewNurbsRenderer();
    current = c;
    worst_offset = 0; vertices = begins = ends = 0;
    last_error = 0;
    gluNurbsCallback(n, GLU_ERROR, (void (CALLBACK *)(void))nurbs_error);
    gluNurbsProperty(n, GLU_NURBS_MODE, GLU_NURBS_TESSELLATOR);
    gluNurbsProperty(n, GLU_AUTO_LOAD_MATRIX, GL_FALSE);
    gluNurbsProperty(n, GLU_SAMPLING_METHOD, GLU_DOMAIN_DISTANCE);
    gluNurbsProperty(n, GLU_U_STEP, 40.0f);
    gluNurbsCallback(n, GLU_NURBS_BEGIN, (void (CALLBACK *)(void))tess_begin);
    gluNurbsCallback(n, GLU_NURBS_VERTEX, (void (CALLBACK *)(void))tess_vertex);
    gluNurbsCallback(n, GLU_NURBS_END, (void (CALLBACK *)(void))tess_end);
    gluBeginCurve(n);
    gluNurbsCurve(n, c->count + c->order, knots, c->dim, cp, c->order, vertex_type(c));
    gluEndCurve(n);
    gluDeleteNurbsRenderer(n);
    double s[3], e[3];
    point(c, first_knot(c), s);
    point(c, last_knot(c), e);
    double gap = hypot(cbeg[0] - s[0], cbeg[1] - s[1]) + hypot(cend[0] - e[0], cend[1] - e[1]);
    report(name, !last_error && vertices > 20 && begins > 0 && begins == ends && worst_offset < 0.01 && gap < 0.01,
           "vertices=%d begin=%d end=%d max_offset_px=%.5f end_gap_px=%.5f error=%u",
           vertices, begins, ends, worst_offset, gap, last_error);
}

static void check_properties(void)
{
    GLUnurbs *n = gluNewNurbsRenderer();
    GLfloat value = -1, mode = -1, culling = -1;
    gluNurbsProperty(n, GLU_SAMPLING_TOLERANCE, 5.0f);
    gluGetNurbsProperty(n, GLU_SAMPLING_TOLERANCE, &value);
    gluNurbsProperty(n, GLU_DISPLAY_MODE, (GLfloat)GLU_OUTLINE_POLYGON);
    gluGetNurbsProperty(n, GLU_DISPLAY_MODE, &mode);
    gluGetNurbsProperty(n, GLU_CULLING, &culling);
    gluDeleteNurbsRenderer(n);
    report("float-abi-properties", value == 5.0f && mode == (GLfloat)GLU_OUTLINE_POLYGON && culling == 0.0f,
           "tolerance=%g display=%g culling=%g", value, mode, culling);
}

static void check_errors(void)
{
    GLfloat knots[8] = {0, 0, 0, 0, 2, 1, 1, 1};   /* decreasing knot sequence */
    GLfloat cp[12] = {0, 0, 0, 1, 1, 0, 2, 1, 0, 3, 0, 0};
    GLUnurbs *n = gluNewNurbsRenderer();
    last_error = 0; error_count = 0;
    gluNurbsCallback(n, GLU_ERROR, (void (CALLBACK *)(void))nurbs_error);
    gluBeginCurve(n);
    gluNurbsCurve(n, 8, knots, 3, cp, 4, GL_MAP1_VERTEX_3);
    /* the bad knots are the first error; the curve then lacks its geometry at gluEndCurve */
    GLenum first = error_count ? first_error : 0;
    gluEndCurve(n);
    int errors_curve = error_count;
    last_error = 0; error_count = 0;
    gluEndCurve(n);                                 /* end without begin */
    GLenum second = error_count ? first_error : 0;
    gluDeleteNurbsRenderer(n);
    const GLubyte *text = gluErrorString(first);
    report("error-callback", first == GLU_NURBS_ERROR4 && second != 0 && text && text[0],
           "decreasing_knots=%u (%s) errors_in_curve=%d last=%u end_without_begin=%u", first,
           text ? (const char *)text : "(null)", errors_curve, last_error, second);
}

/* ---------- surfaces ---------- */

typedef struct { double cp[4][4][3]; } patch_t;

static void bezier3(const double c[4], double t, double *v, double *d)
{
    double s = 1 - t;
    *v = s * s * s * c[0] + 3 * s * s * t * c[1] + 3 * s * t * t * c[2] + t * t * t * c[3];
    if (d) *d = 3 * (s * s * (c[1] - c[0]) + 2 * s * t * (c[2] - c[1]) + t * t * (c[3] - c[2]));
}

static void patch_point(const patch_t *p, double u, double v, double out[3], double normal[3])
{
    double du[3], dv[3];
    for (int m = 0; m < 3; m++) {
        double col[4], dcol[4], tmp;
        for (int i = 0; i < 4; i++) {
            double row[4];
            for (int j = 0; j < 4; j++) row[j] = p->cp[i][j][m];
            bezier3(row, v, &col[i], &dcol[i]);
        }
        bezier3(col, u, &out[m], &du[m]);
        bezier3(dcol, u, &dv[m], &tmp);
    }
    if (normal) {
        normal[0] = du[1] * dv[2] - du[2] * dv[1];
        normal[1] = du[2] * dv[0] - du[0] * dv[2];
        normal[2] = du[0] * dv[1] - du[1] * dv[0];
        double l = sqrt(normal[0] * normal[0] + normal[1] * normal[1] + normal[2] * normal[2]);
        if (l > 0) for (int m = 0; m < 3; m++) normal[m] /= l;
    }
}

static void make_patch(patch_t *p)
{
    for (int i = 0; i < 4; i++)
        for (int j = 0; j < 4; j++) {
            p->cp[i][j][0] = 70 + 125 * i + 25 * sin(j);
            p->cp[i][j][1] = 70 + 125 * j + 20 * cos(i * 1.3);
            p->cp[i][j][2] = ((i == 1 || i == 2) && (j == 1 || j == 2)) ? 160 : 0;
        }
}

static int in_hole(double u, double v) { return hypot(u - 0.5, v - 0.5) < 0.25; }

static void glu_patch(const patch_t *p, int trim, GLenum display)
{
    GLfloat knots[8] = {0, 0, 0, 0, 1, 1, 1, 1}, cp[4][4][3];
    for (int i = 0; i < 4; i++) for (int j = 0; j < 4; j++) for (int m = 0; m < 3; m++) cp[i][j][m] = (GLfloat)p->cp[i][j][m];
    GLUnurbs *n = gluNewNurbsRenderer();
    gluNurbsCallback(n, GLU_ERROR, (void (CALLBACK *)(void))nurbs_error);
    gluNurbsProperty(n, GLU_SAMPLING_TOLERANCE, 2.0f);
    gluNurbsProperty(n, GLU_DISPLAY_MODE, (GLfloat)display);
    gluBeginSurface(n);
    gluNurbsSurface(n, 8, knots, 8, knots, 4 * 3, 3, &cp[0][0][0], 4, 4, GL_MAP2_VERTEX_3);
    if (trim) {
        /* The outer boundary as a counterclockwise piecewise linear loop.  SGI's trimming
         * tessellator puts surface vertices on a trimmed edge only at the loop's points, so
         * with just the four corners the screen-space edges would come out straight. */
        enum { SIDE = 64 };
        static GLfloat outer[4 * SIDE + 1][2];
        for (int i = 0; i < SIDE; i++) {
            GLfloat s = (GLfloat)i / SIDE;
            outer[i][0] = s;              outer[i][1] = 0;
            outer[SIDE + i][0] = 1;       outer[SIDE + i][1] = s;
            outer[2 * SIDE + i][0] = 1 - s; outer[2 * SIDE + i][1] = 1;
            outer[3 * SIDE + i][0] = 0;   outer[3 * SIDE + i][1] = 1 - s;
        }
        outer[4 * SIDE][0] = 0; outer[4 * SIDE][1] = 0;
        gluBeginTrim(n);
        gluPwlCurve(n, 4 * SIDE + 1, &outer[0][0], 2, GLU_MAP1_TRIM_2);
        gluEndTrim(n);
        /* clockwise circle of radius 0.25 around (0.5, 0.5): a hole */
        curve_t c;
        make_circle(&c, 0.5, 0.5, 0.25);
        GLfloat ck[16], ccp[9][3];
        for (int i = 0; i < 12; i++) ck[i] = (GLfloat)c.knots[i];
        for (int i = 0; i < 9; i++) {
            ccp[i][0] = (GLfloat)c.cp[i][0]; ccp[i][1] = (GLfloat)(2 * 0.5 * c.cp[i][3] - c.cp[i][1]);
            ccp[i][2] = (GLfloat)c.cp[i][3];
        }
        gluBeginTrim(n);
        gluNurbsCurve(n, 12, ck, 3, &ccp[0][0], 3, GLU_MAP1_TRIM_3);
        gluEndTrim(n);
    }
    gluEndSurface(n);
    gluDeleteNurbsRenderer(n);
}

static void reference_patch(const patch_t *p, int trim, int lighting)
{
    const int N = 256;
    double a[3], b[3], na[3], nb[3];
    for (int i = 0; i < N; i++) {
        glBegin(GL_QUAD_STRIP);
        for (int j = 0; j <= N; j++) {
            double u0 = (double)i / N, u1 = (double)(i + 1) / N, v = (double)j / N;
            if (trim && j < N && in_hole((u0 + u1) / 2, v + 0.5 / N)) {
                glEnd(); glBegin(GL_QUAD_STRIP);
                continue;
            }
            patch_point(p, u0, v, a, na);
            patch_point(p, u1, v, b, nb);
            if (lighting) glNormal3dv(na);
            glVertex3dv(a);
            if (lighting) glNormal3dv(nb);
            glVertex3dv(b);
        }
        glEnd();
    }
}

static void setup_lighting(void)
{
    GLfloat pos[4] = {0.3f, 0.5f, 1.0f, 0.0f}, white[4] = {1, 1, 1, 1}, amb[4] = {0.1f, 0.1f, 0.1f, 1};
    glEnable(GL_LIGHTING); glEnable(GL_LIGHT0);
    glLightfv(GL_LIGHT0, GL_POSITION, pos);
    glLightfv(GL_LIGHT0, GL_DIFFUSE, white);
    glLightModelfv(GL_LIGHT_MODEL_AMBIENT, amb);
    glLightModeli(GL_LIGHT_MODEL_TWO_SIDE, GL_TRUE);
    glEnable(GL_NORMALIZE);
    /* GLU draws surfaces through GL evaluators: their normals come from GL_AUTO_NORMAL */
    glEnable(GL_AUTO_NORMAL);
}

static void check_surface(const char *name, int trim)
{
    patch_t p;
    make_patch(&p);
    setup_2d();
    last_error = 0;
    glu_patch(&p, trim, GLU_FILL);
    grab(pixels_a);
    setup_2d();
    reference_patch(&p, trim, 0);
    grab(pixels_b);
    if (last_error) report(name, 0, "glu_error=%u", last_error);
    else compare_fill(name, trim ? 0.03 : 0.02);
}

static void check_surface_lighting(void)
{
    patch_t p;
    make_patch(&p);
    setup_2d(); setup_lighting();
    glu_patch(&p, 0, GLU_FILL);
    grab(pixels_a);
    setup_2d(); setup_lighting();
    reference_patch(&p, 0, 1);
    grab(pixels_b);
    glDisable(GL_LIGHTING);
    long sum = 0, n = 0, big = 0;
    for (int i = 0; i < W * H; i++) {
        int a = pixels_a[i * 4 + 1], b = pixels_b[i * 4 + 1];
        if (!a && !b) continue;
        n++;
        sum += abs(a - b);
        if (abs(a - b) > 24) big++;
    }
    save("surface-lit-glu", pixels_a);
    save("surface-lit-ref", pixels_b);
    double mean = n ? (double)sum / n : 999;
    report("surface-lit-normals", n > 1000 && mean < 4.0 && big < n / 50,
           "pixels=%ld mean_abs_diff=%.2f over24=%ld", n, mean, big);
}

static void picture_modes(void)
{
    patch_t p;
    make_patch(&p);
    setup_2d(); glu_patch(&p, 1, GLU_OUTLINE_POLYGON); grab(pixels_a); save("surface-outline-polygon", pixels_a);
    setup_2d(); glu_patch(&p, 1, GLU_OUTLINE_PATCH); grab(pixels_a); save("surface-outline-patch", pixels_a);
    int n = 0;
    for (int i = 0; i < W * H; i++) n += pixels_a[i * 4] > 100;
    report("surface-outline-patch-drawn", n > 500, "lit_px=%d", n);
}

static void check_perspective(void)
{
    /* The same curve under a perspective view: GLU must sample in screen space. */
    curve_t c;
    make_wave(&c, 4, 14);
    for (int i = 0; i < c.count; i++) {
        c.cp[i][0] = (c.cp[i][0] - 256) / 256.0;
        c.cp[i][1] = (c.cp[i][1] - 256) / 256.0;
        c.cp[i][2] = sin(i * 0.7) * 0.5;
    }
    for (int pass = 0; pass < 2; pass++) {
        glViewport(0, 0, W, H);
        glMatrixMode(GL_PROJECTION); glLoadIdentity(); gluPerspective(40, 1, 0.5, 20);
        glMatrixMode(GL_MODELVIEW); glLoadIdentity(); gluLookAt(0.6, 0.8, 3.2, 0, 0, 0, 0, 1, 0);
        glClearColor(0, 0, 0, 1); glClear(GL_COLOR_BUFFER_BIT); glColor3f(1, 1, 1);
        glDisable(GL_LIGHTING); glDisable(GL_DEPTH_TEST);
        if (pass == 0) glu_curve(&c, 1.0f, 0); else reference_curve(&c, 8192);
        grab(pass == 0 ? pixels_a : pixels_b);
    }
    compare_lines("curve-perspective", 2.5);
}

static void check_performance(void)
{
    curve_t c;
    make_wave(&c, 4, 14);
    LARGE_INTEGER f, t0, t1, t2;
    QueryPerformanceFrequency(&f);
    const int N = 2000;
    setup_2d();
    glFinish();
    QueryPerformanceCounter(&t0);
    for (int i = 0; i < N; i++) glu_curve(&c, 5.0f, 0);
    glFinish();
    QueryPerformanceCounter(&t1);
    grab(pixels_a);
    /* the same picture from a 64-point polyline per curve */
    setup_2d();
    glFinish();
    LARGE_INTEGER s0;
    QueryPerformanceCounter(&s0);
    for (int i = 0; i < N; i++) reference_curve(&c, 64);
    glFinish();
    QueryPerformanceCounter(&t2);
    double glu_us = (t1.QuadPart - t0.QuadPart) * 1e6 / f.QuadPart / N;
    double poly_us = (t2.QuadPart - s0.QuadPart) * 1e6 / f.QuadPart / N;
    report("performance", glu_us < 2000, "curves=%d glu_us_per_curve=%.1f polyline64_us_per_curve=%.1f", N, glu_us, poly_us);
}

int main(int argc, char **argv)
{
    if (argc > 1) outdir = argv[1];
    if (!create_gl()) { printf("CHECK gl-context FAIL no context\n"); return 100; }
    printf("GL_RENDERER %s\nGL_VERSION %s\nGLU_VERSION %s\n", glGetString(GL_RENDERER), glGetString(GL_VERSION),
           gluGetString(GLU_VERSION));
    GLint order = 0;
    glGetIntegerv(GL_MAX_EVAL_ORDER, &order);
    printf("GL_MAX_EVAL_ORDER %d\n", order);
    fflush(stdout);

    curve_t c;
    check_properties();
    make_wave(&c, 4, 14);  check_curve("curve-cubic-tol5-sw", &c, 5.0f, 0);
    make_wave(&c, 4, 14);  check_curve("curve-cubic-tol1", &c, 1.0f, 0);
    make_wave(&c, 4, 40);  check_curve("curve-cubic-40cp-tol0.5", &c, 0.5f, 0);
    make_wave(&c, 2, 30);  check_curve("curve-linear", &c, 1.0f, 0);
    make_wave(&c, 8, 20);  check_curve("curve-order8", &c, 1.0f, 0);
    make_wave(&c, 12, 24); check_curve("curve-order12", &c, 1.0f, 0);
    make_wave(&c, 4, 14);  check_curve("curve-outline-polygon-rtfunction", &c, 20.0f, GLU_OUTLINE_POLYGON);
    make_circle(&c, 256, 256, 180); check_curve("curve-rational-circle", &c, 1.0f, 0);
    make_circle(&c, 256, 256, 180); check_curve("curve-rational-circle-tol5", &c, 5.0f, 0);
    check_perspective();
    check_display_list();
    check_texture_curve();
    check_texture_curve_sw();
    make_wave(&c, 4, 14);  check_tessellator("tessellator-cubic", &c);
    make_circle(&c, 256, 256, 180); check_tessellator("tessellator-rational-circle", &c);
    check_errors();
    check_surface("surface-fill", 0);
    check_surface("surface-trimmed-hole", 1);
    check_surface_lighting();
    picture_modes();
    check_performance();
    GLenum e = glGetError();
    report("gl-error-clean", e == GL_NO_ERROR, "glGetError=0x%x", e);
    printf("SUMMARY checks=%d failed=%d\n", checks, failures);
    fflush(stdout);
    DestroyWindow(window);
    return failures;
}
