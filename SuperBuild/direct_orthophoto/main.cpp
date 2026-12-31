// Draws an orthophoto straight from a surface model, without a mesh or textures.
//
// The orthophoto is divided in cells of a few pixels. Each one takes its colors from a
// single photo, preferably one taken from right above, and the photos are evened out
// where they meet.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include <gdal_priv.h>
#include <ogr_spatialref.h>
#include <omp.h>
#include <opencv2/core.hpp>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>

namespace {

const int CELL = 12;           // pixels of the orthophoto per cell
const int CANDIDATES = 48;     // photos considered for each cell
const int FILL = 6;            // cells to fill inside of something that moved
const int SWEEPS = 24;         // to choose the photos
const float LAMBDA = 0.1f;     // how freely the color correction of a photo can change
const float HIDDEN = 1e-4f;    // quality of a photo that does not see the cell
const float OUTLIER = 1e-5f;   // quality of a photo that sees something else
const int MARGIN = 24;         // pixels at the border of the photos that are not used
const float STEP = 0.5f;       // height difference (m) around a cell that makes the viewing angle matter
const int SIMILAR = 20;        // largest color difference between photos that show the same thing
const float PRESENCE = 0.3f;   // share of the photos that must show a whole object to keep it

// Position in the original photo for some pixels of the undistorted one:
// every few of them, plus the last one
struct Mapping {
    int width = 0, height = 0;       // of the photo
    int cols = 0, rows = 0, step = 1;
    std::vector<float> x, y;
};

struct View {
    std::string path;
    int width, height;
    double f, R[9], t[3], C[3];
    std::shared_ptr<Mapping> mapping;

    // pixel of the undistorted photo where a point is seen
    inline bool project(double X, double Y, double Z, double &u, double &v) const {
        const double z = R[6]*X + R[7]*Y + R[8]*Z + t[2];
        if (z <= 0) return false;
        u = f*(R[0]*X + R[1]*Y + R[2]*Z + t[0])/z + width*0.5 - 0.5;
        v = f*(R[3]*X + R[4]*Y + R[5]*Z + t[1])/z + height*0.5 - 0.5;
        return true;
    }

    // same, in the file that is read
    inline bool toFile(double &u, double &v, int margin) const {
        if (!(u >= margin && v >= margin && u < width - 1 - margin && v < height - 1 - margin)) return false;
        if (!mapping) return true;
        const Mapping &m = *mapping;
        const int c = std::min((int)u/m.step, m.cols - 2), r = std::min((int)v/m.step, m.rows - 2);
        const float a = (float)(u - c*m.step)/std::min(m.step, m.width - 1 - c*m.step);
        const float b = (float)(v - r*m.step)/std::min(m.step, m.height - 1 - r*m.step);
        const size_t i = (size_t)r*m.cols + c, j = i + m.cols;
        u = (m.x[i]*(1 - a) + m.x[i+1]*a)*(1 - b) + (m.x[j]*(1 - a) + m.x[j+1]*a)*b;
        v = (m.y[i]*(1 - a) + m.y[i+1]*a)*(1 - b) + (m.y[j]*(1 - a) + m.y[j+1]*a)*b;
        return u >= 0 && v >= 0 && u < m.width - 1 && v < m.height - 1;
    }
};

struct Candidate {
    float quality = 0;
    int32_t view = -1;
    uint8_t color[3] = {0, 0, 0};
    uint8_t detail = 0;  // how much the brightness varies inside the cell
    uint8_t outlier : 1, hidden : 1, edge : 1, fill : 1;
    Candidate(): outlier(0), hidden(0), edge(0), fill(0) {}
};

struct Timer {
    std::chrono::steady_clock::time_point last = std::chrono::steady_clock::now();
    void operator()(const std::string &name) {
        const auto now = std::chrono::steady_clock::now();
        std::printf("%s: %.1f s\n", name.c_str(), std::chrono::duration<double>(now - last).count());
        std::fflush(stdout);
        last = now;
    }
};

// Exceptions can't leave a parallel region
class Errors {
    std::mutex mutex;
    std::string message;
public:
    template<class F> void run(F f) {
        try { f(); } catch (const std::exception &e) {
            std::lock_guard<std::mutex> lock(mutex);
            if (message.empty()) message = e.what();
        }
    }
    void check() { if (!message.empty()) throw std::runtime_error(message); }
};

struct Surface {
    int width, height;
    double x0, y0, dx, dy;
    std::vector<float> z;
    std::vector<uint8_t> valid;

    explicit Surface(const std::string &path) {
        std::unique_ptr<GDALDataset, void(*)(GDALDataset*)> d((GDALDataset*)GDALOpen(path.c_str(), GA_ReadOnly), [](GDALDataset *p) { if (p) GDALClose(p); });
        if (!d) throw std::runtime_error("Cannot open " + path);
        width = d->GetRasterXSize(); height = d->GetRasterYSize();
        double g[6];
        if (d->GetGeoTransform(g) != CE_None) throw std::runtime_error("No georeference in " + path);
        x0 = g[0]; dx = g[1]; y0 = g[3]; dy = g[5];
        z.resize((size_t)width*height); valid.resize(z.size());
        GDALRasterBand *band = d->GetRasterBand(1);
        if (band->RasterIO(GF_Read, 0, 0, width, height, z.data(), width, height, GDT_Float32, 0, 0) != CE_None)
            throw std::runtime_error("Cannot read " + path);
        int has = 0;
        const float nodata = (float)band->GetNoDataValue(&has);
        double sum = 0; int64_t count = 0;
        #pragma omp parallel for reduction(+:sum,count)
        for (int64_t i = 0; i < (int64_t)z.size(); ++i) {
            valid[i] = std::isfinite(z[i]) && !(has && z[i] == nodata);
            if (valid[i]) { sum += z[i]; ++count; }
        }
        if (!count) throw std::runtime_error("The surface model is empty");
        const float mean = (float)(sum/count);
        #pragma omp parallel for
        for (int64_t i = 0; i < (int64_t)z.size(); ++i) if (!valid[i]) z[i] = mean;
    }

    inline float at(double x, double y) const {
        const double c = std::min(std::max((x - x0)/dx - 0.5, 0.0), width - 1.001);
        const double r = std::min(std::max((y - y0)/dy - 0.5, 0.0), height - 1.001);
        const int i = (int)c, j = (int)r;
        const float a = (float)(c - i), b = (float)(r - j);
        const float *p = &z[(size_t)j*width + i], *q = p + (width > 1 && j + 1 < height ? width : 0);
        const int n = i + 1 < width ? 1 : 0;
        return (p[0]*(1 - a) + p[n]*a)*(1 - b) + (q[0]*(1 - a) + q[n]*a)*b;
    }
    inline bool isValid(double x, double y) const {
        const int c = (int)std::floor((x - x0)/dx), r = (int)std::floor((y - y0)/dy);
        return c >= 0 && r >= 0 && c < width && r < height && valid[(size_t)r*width + c];
    }
};

std::vector<View> readViews(const std::string &path) {
    // each line: width height focal rotation(9) translation(3) mapping image
    std::ifstream file(path);
    if (!file) throw std::runtime_error("Cannot open " + path);
    std::map<std::string, std::shared_ptr<Mapping>> mappings;
    std::vector<View> views;
    std::string line;
    while (std::getline(file, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty()) continue;
        std::istringstream in(line);
        View v; std::string mapping;
        in >> v.width >> v.height >> v.f;
        for (double &r: v.R) in >> r;
        for (double &t: v.t) in >> t;
        in >> mapping >> std::ws;
        std::getline(in, v.path);
        if (!in && v.path.empty()) throw std::runtime_error("Cannot understand: " + line);
        for (int i = 0; i < 3; ++i)
            v.C[i] = -(v.R[i]*v.t[0] + v.R[3+i]*v.t[1] + v.R[6+i]*v.t[2]);
        if (mapping != "-") {
            auto &m = mappings[mapping];
            if (!m) {
                // relative to the list, as the names have no spaces
                const size_t slash = path.find_last_of("/\\");
                const std::string full = (slash == std::string::npos ? "" : path.substr(0, slash + 1)) + mapping;
                m = std::make_shared<Mapping>();
                m->width = v.width; m->height = v.height;
                std::ifstream raw(full, std::ios::binary);
                int32_t header[3] = {0, 0, 0};
                raw.read((char*)header, sizeof(header));
                m->cols = header[0]; m->rows = header[1]; m->step = header[2];
                if (!raw || m->cols < 2 || m->rows < 2 || m->step < 1 || (m->cols - 2)*(int64_t)m->step >= v.width - 1 || (m->rows - 2)*(int64_t)m->step >= v.height - 1)
                    throw std::runtime_error("Cannot understand " + full);
                m->x.resize((size_t)m->cols*m->rows); m->y.resize(m->x.size());
                raw.read((char*)m->x.data(), m->x.size()*sizeof(float));
                raw.read((char*)m->y.data(), m->y.size()*sizeof(float));
                if (!raw) throw std::runtime_error("Cannot read " + full);
            }
            v.mapping = m;
        }
        views.push_back(v);
    }
    if (views.empty()) throw std::runtime_error("No photos in " + path);
    return views;
}

cv::Mat load(const View &v, int reduce = 1) {
    int flags = cv::IMREAD_COLOR;
    if (reduce == 2) flags = cv::IMREAD_REDUCED_COLOR_2;
    if (reduce == 4) flags = cv::IMREAD_REDUCED_COLOR_4;
    if (reduce == 8) flags = cv::IMREAD_REDUCED_COLOR_8;
    cv::Mat image = cv::imread(v.path, flags | cv::IMREAD_IGNORE_ORIENTATION);
    if (image.empty()) throw std::runtime_error("Cannot read " + v.path);
    if (reduce == 1 && (image.cols != v.width || image.rows != v.height))
        throw std::runtime_error("Unexpected size of " + v.path);
    return image;
}

inline void sample(const cv::Mat &m, double u, double v, float *out) {
    u = std::min(std::max(u, 0.0), m.cols - 1.001); v = std::min(std::max(v, 0.0), m.rows - 1.001);
    const int c = (int)u, r = (int)v;
    const float a = (float)(u - c), b = (float)(v - r);
    const uint8_t *p = m.ptr<uint8_t>(r) + 3*c, *q = m.ptr<uint8_t>(r + 1) + 3*c;
    const float w0 = (1 - a)*(1 - b), w1 = a*(1 - b), w2 = (1 - a)*b, w3 = a*b;
    for (int k = 0; k < 3; ++k) out[k] = p[k]*w0 + p[k+3]*w1 + q[k]*w2 + q[k+3]*w3;
}

class Ortho {
    const Surface &surface;
    std::vector<View> &views;
    double xMin, yMax, gsd, agreement;
    bool whole;
    int width, height, cw, ch;
    std::vector<float> cz, ctop;
    std::vector<uint8_t> has;
    std::vector<Candidate> candidates;
    std::vector<int32_t> label;
    std::vector<cv::Vec3f> correction;
    std::vector<uint16_t> acc;     // color, with 7 bits for the fraction
    std::vector<uint16_t> weight;
    Timer timer;

    inline size_t cell(int r, int c) const { return (size_t)r*cw + c; }
    inline double X(double c) const { return xMin + (c + 0.5)*gsd; }
    inline double Y(double r) const { return yMax - (r + 0.5)*gsd; }
    inline double cellX(int c) const { return X(c*CELL + (CELL - 1)*0.5); }
    inline double cellY(int r) const { return Y(r*CELL + (CELL - 1)*0.5); }

    const Candidate *find(size_t i, int32_t view) const {
        const Candidate *c = &candidates[i*CANDIDATES];
        for (int k = 0; k < CANDIDATES && c[k].view >= 0; ++k) if (c[k].view == view) return c + k;
        return nullptr;
    }

    void prepare() {
        cz.resize((size_t)cw*ch); ctop.resize(cz.size()); has.assign(cz.size(), 0);
        const double d = std::abs(surface.dx);
        #pragma omp parallel for schedule(dynamic, 16)
        for (int r = 0; r < ch; ++r) for (int c = 0; c < cw; ++c) {
            const double x = cellX(c), y = cellY(r);
            float sum = 0;
            for (int j = -2; j <= 2; ++j) for (int i = -2; i <= 2; ++i) sum += surface.at(x + i*d, y + j*d);
            cz[cell(r, c)] = sum/25; ctop[cell(r, c)] = surface.at(x, y);
            has[cell(r, c)] = surface.isValid(x, y);
        }
    }

    // adds the photo to the best ones of each cell that it sees
    void look(int index, float top, std::vector<std::mutex> &locks) {
        const View &v = views[index];
        // cells inside the photo: seen from above, they form a compact area
        int r0 = ch, r1 = -1, c0 = cw, c1 = -1;
        double depth = 0; size_t count = 0;
        for (int r = 0; r < ch; r += 2) for (int c = 0; c < cw; c += 2) {
            const size_t i = cell(r, c);
            double x, y;
            if (!has[i] || !v.project(cellX(c), cellY(r), cz[i], x, y) || x < 0 || y < 0 || x >= v.width || y >= v.height) continue;
            r0 = std::min(r0, r); r1 = std::max(r1, r); c0 = std::min(c0, c); c1 = std::max(c1, c);
            depth += v.C[2] - cz[i]; ++count;
        }
        if (!count) return;
        r0 = std::max(r0 - 2, 0); c0 = std::max(c0 - 2, 0); r1 = std::min(r1 + 2, ch - 1); c1 = std::min(c1 + 2, cw - 1);
        // average the pixels of a cell
        const int scale = std::max(1, (int)std::lround(CELL*gsd*v.f/std::max(depth/count, 1e-3)));
        const std::string ext = v.path.size() > 4 ? v.path.substr(v.path.size() - 4) : "";
        const bool jpeg = (ext == ".jpg" || ext == ".JPG" || ext == "jpeg" || ext == "JPEG");
        // a few pixels per cell are needed to tell how much it varies
        const int reduce = jpeg ? (scale >= 4 ? 4 : scale >= 2 ? 2 : 1) : 1;
        cv::Mat small, deviation;
        {
            cv::Mat image = load(v, reduce);
            cv::resize(image, small, cv::Size(std::max(2, v.width/scale), std::max(2, v.height/scale)), 0, 0, cv::INTER_AREA);
            cv::Mat grey, squares, mean;
            cv::cvtColor(image, grey, cv::COLOR_BGR2GRAY);
            grey.convertTo(grey, CV_32F);
            cv::multiply(grey, grey, squares);
            cv::resize(squares, deviation, small.size(), 0, 0, cv::INTER_AREA);
            cv::resize(grey, mean, small.size(), 0, 0, cv::INTER_AREA);
            deviation -= mean.mul(mean);
            cv::max(deviation, 0, deviation);
            cv::sqrt(deviation, deviation);
        }
        const double sx = (double)small.cols/v.width, sy = (double)small.rows/v.height;
        const double tilt = v.R[8]*v.R[8];
        const double size = CELL*gsd;
        std::vector<Candidate> row(cw);
        for (int r = r0; r <= r1; ++r) {
            int first = cw, last = -1;
            for (int c = c0; c <= c1; ++c) {
                const size_t i = cell(r, c);
                double x, y;
                if (!has[i] || !v.project(cellX(c), cellY(r), cz[i], x, y) || !v.toFile(x, y, MARGIN)) continue;
                const double dx = v.C[0] - cellX(c), dy = v.C[1] - cellY(r), dz = v.C[2] - cz[i];
                if (dz <= 0) continue;
                const double cos2 = dz*dz/(dx*dx + dy*dy + dz*dz);
                Candidate &q = row[c];
                q.quality = (float)(cos2*cos2*tilt); q.view = index;
                // hidden if the surface rises above the line to the camera
                const double end = std::min((double)top, dz*0.9);
                for (double rise = 0.25; rise < end; rise = rise*1.25 + 0.05) {
                    const int cc = (int)std::lround(c + dx*rise/dz/size), rr = (int)std::lround(r - dy*rise/dz/size);
                    if (cc < 0 || rr < 0 || cc >= cw || rr >= ch) break;
                    if (ctop[cell(rr, cc)] > cz[i] + rise + 0.15) { q.quality *= HIDDEN; q.hidden = 1; break; }
                }
                float color[3];
                sample(small, (x + 0.5)*sx - 0.5, (y + 0.5)*sy - 0.5, color);
                for (int k = 0; k < 3; ++k) q.color[k] = (uint8_t)(color[k] + 0.5f);
                const int sc = std::min(std::max((int)((x + 0.5)*sx), 0), deviation.cols - 1);
                const int sr = std::min(std::max((int)((y + 0.5)*sy), 0), deviation.rows - 1);
                q.detail = (uint8_t)std::min(255.f, deviation.at<float>(sr, sc));
                first = std::min(first, c); last = c;
            }
            if (last < 0) continue;
            std::lock_guard<std::mutex> lock(locks[r]);
            for (int c = first; c <= last; ++c) {
                Candidate q = row[c]; row[c] = Candidate();
                if (q.view < 0) continue;
                Candidate *best = &candidates[cell(r, c)*CANDIDATES];
                // the order of the photos doesn't change the result
                for (int k = 0; k < CANDIDATES; ++k)
                    if (best[k].view < 0 || q.quality > best[k].quality || (q.quality == best[k].quality && q.view < best[k].view)) std::swap(q, best[k]);
            }
        }
    }

    static float median(float *v, int n) {
        std::nth_element(v, v + n/2, v + n);
        if (n % 2) return v[n/2];
        return (v[n/2] + *std::max_element(v, v + n/2))*0.5f;
    }

    // Photos with a color unlike most of the others: something that moved, or a wrong height.
    // The photos from right above are often taken within seconds, and can all show the same
    // vehicle waiting there. So all the photos have a say, also those that see it from the side.
    void findOutliers() {
        const int NEAR = 20;
        #pragma omp parallel for schedule(dynamic, 1024)
        for (int64_t i = 0; i < (int64_t)has.size(); ++i) {
            Candidate *c = &candidates[i*CANDIDATES];
            int n = 0, seen[CANDIDATES], m = 0;
            while (n < CANDIDATES && c[n].view >= 0) ++n;
            if (!n) { has[i] = 0; continue; }
            for (int j = 0; j < n; ++j) if (!c[j].hidden) seen[m++] = j;
            if (m < 4) continue;
            // the color that most photos agree on
            const auto differ = [](const Candidate &a, const Candidate &b) {
                int d = 0;
                for (int k = 0; k < 3; ++k) d = std::max(d, std::abs(a.color[k] - b.color[k]));
                return d;
            };
            int most = 0, center = 0;
            for (int a = 0; a < m; ++a) {
                int count = 0;
                for (int b = 0; b < m; ++b) count += differ(c[seen[a]], c[seen[b]]) <= NEAR;
                if (count > most) { most = count; center = seen[a]; }
            }
            float mid[3] = {0, 0, 0}, v[CANDIDATES], dev[CANDIDATES];
            if (most*3 >= m) {
                for (int a = 0; a < m; ++a) if (differ(c[seen[a]], c[center]) <= NEAR)
                    for (int k = 0; k < 3; ++k) mid[k] += (float)c[seen[a]].color[k]/most;
            } else {
                for (int k = 0; k < 3; ++k) { for (int a = 0; a < m; ++a) v[a] = c[seen[a]].color[k]; mid[k] = median(v, m); }
            }
            for (int j = 0; j < n; ++j) {
                dev[j] = 0;
                for (int k = 0; k < 3; ++k) dev[j] = std::max(dev[j], std::abs(c[j].color[k] - mid[k]));
            }
            // how much the ones that agree vary
            int near = 0;
            for (int a = 0; a < m; ++a) if (most*3 < m || differ(c[seen[a]], c[center]) <= NEAR) v[near++] = dev[seen[a]];
            // things look more alike in the shade
            const float light = std::max(mid[0], std::max(mid[1], mid[2]));
            const float limit = std::max(std::min(20.f, 4 + light*0.1f), 4*median(v, near));
            for (int j = 0; j < n; ++j) if (dev[j] > limit) { c[j].quality *= OUTLIER; c[j].outlier = 1; }
        }
        // Parts of something that moved can look normal: those that are mostly surrounded by
        // the rest of it are not, and it's better to stay away from its edge
        const auto around = [&](int r, int c, int32_t view) {
            int n = 0;
            for (int y = std::max(r - 1, 0); y <= std::min(r + 1, ch - 1); ++y) for (int x = std::max(c - 1, 0); x <= std::min(c + 1, cw - 1); ++x) {
                const Candidate *o = find(cell(y, x), view);
                n += o && o->outlier;
            }
            return n;
        };
        for (int pass = 0; pass <= FILL; ++pass) {
            #pragma omp parallel for schedule(dynamic, 16)
            for (int r = 0; r < ch; ++r) for (int c = 0; c < cw; ++c) {
                Candidate *mine = &candidates[cell(r, c)*CANDIDATES];
                for (int k = 0; k < CANDIDATES && mine[k].view >= 0; ++k) {
                    if (mine[k].outlier) continue;
                    const int n = around(r, c, mine[k].view);
                    mine[k].edge = n >= 2; mine[k].fill = n >= 5;
                }
            }
            if (pass == FILL) break;
            #pragma omp parallel for schedule(static)
            for (int64_t i = 0; i < (int64_t)candidates.size(); ++i) {
                Candidate &c = candidates[i];
                if (c.view < 0 || !c.fill) continue;
                c.fill = 0; c.outlier = 1; c.quality *= OUTLIER;
            }
        }
    }

    static int differ(const Candidate &a, const Candidate &b) {
        int d = 0;
        for (int k = 0; k < 3; ++k) d = std::max(d, std::abs(a.color[k] - b.color[k]));
        return d;
    }

    // Gaussian clamping of the colors, as texrecon does it for the faces of a mesh
    static void clampColors(Candidate *c, const int *seen, int m) {
        cv::Vec3d color[CANDIDATES], mean;
        cv::Matx33d inverse;
        bool in[CANDIDATES], found = false;
        for (int a = 0; a < m; ++a) {
            const Candidate &q = c[seen[a]];
            color[a] = cv::Vec3d(q.color[0], q.color[1], q.color[2])*(1/255.0);
            in[a] = true;
        }
        for (int i = 0; i < 10; ++i) {
            int n = 0;
            mean = cv::Vec3d(0, 0, 0);
            for (int a = 0; a < m; ++a) if (in[a]) { mean += color[a]; ++n; }
            if (n < 4) break;
            mean *= 1.0/n;
            cv::Matx33d covariance = cv::Matx33d::zeros();
            for (int a = 0; a < m; ++a) if (in[a]) { const cv::Vec3d d = color[a] - mean; covariance += d*d.t()*(1.0/(n - 1)); }
            double largest = 0;
            for (int k = 0; k < 9; ++k) largest = std::max(largest, std::abs(covariance.val[k]));
            if (largest < 5e-4) break;
            bool invertible = false;
            inverse = covariance.inv(cv::DECOMP_LU, &invertible);
            if (!invertible) break;
            found = true;
            for (int a = 0; a < m; ++a) { const cv::Vec3d d = color[a] - mean; in[a] = std::exp(-0.5*d.dot(inverse*d)) >= 6e-3; }
        }
        if (found) for (int a = 0; a < m; ++a) if (!in[a] && !c[seen[a]].outlier) { c[seen[a]].quality *= OUTLIER; c[seen[a]].outlier = 1; }
    }

    // Thin things in the air and steep places, which findOutliers can't tell apart
    void refine() {
        const double reach = CELL*gsd*2;
        #pragma omp parallel for schedule(dynamic, 1024)
        for (int64_t i = 0; i < (int64_t)has.size(); ++i) {
            if (!has[i]) continue;
            Candidate *c = &candidates[i*CANDIDATES];
            int seen[CANDIDATES], m = 0;
            for (int j = 0; j < CANDIDATES && c[j].view >= 0; ++j) if (!c[j].hidden) seen[m++] = j;
            clampColors(c, seen, m);
            // Busier than the same place in most photos: something thin in front of it, such
            // as branches, which are not part of the surface model
            if (m >= 4) {
                float v[CANDIDATES];
                for (int a = 0; a < m; ++a) v[a] = c[seen[a]].detail;
                std::nth_element(v, v + m/4, v + m);
                const float limit = 1.6f*v[m/4] + 6;
                for (int a = 0; a < m; ++a) {
                    Candidate &q = c[seen[a]];
                    if (q.detail > limit && !q.outlier) { q.quality *= 0.05f; q.edge = 1; }
                }
            }
            // Where the height jumps, photos differ because of the viewing angle, not because
            // one of them is wrong: take the one from most directly above. Unless most of them
            // still agree, as then something probably moved
            const double x = cellX(i%cw), y = cellY(i/cw);
            float low = std::numeric_limits<float>::max(), high = -low;
            for (int j = -3; j <= 3; ++j) for (int k = -3; k <= 3; ++k) {
                const float z = surface.at(x + k*reach/3, y + j*reach/3);
                low = std::min(low, z); high = std::max(high, z);
            }
            if (high - low < STEP) continue;
            if (m >= 4) {
                int most = 0;
                for (int a = 0; a < m; ++a) {
                    int n = 0;
                    for (int b = 0; b < m; ++b) n += differ(c[seen[a]], c[seen[b]]) <= SIMILAR;
                    most = std::max(most, n);
                }
                if (most >= agreement*m) continue;
            }
            float best = 0;
            for (int a = 0; a < m; ++a) {
                Candidate &q = c[seen[a]];
                const View &v = views[q.view];
                const double dx = v.C[0] - x, dy = v.C[1] - y, dz = v.C[2] - cz[i];
                const double cos2 = dz*dz/(dx*dx + dy*dy + dz*dz);
                q.quality = (float)(cos2*cos2*v.R[8]*v.R[8]); q.outlier = 0; q.edge = 0;
                best = std::max(best, q.quality);
            }
            if (best > 0) for (int a = 0; a < m; ++a) c[seen[a]].quality *= (float)std::pow(c[seen[a]].quality/best, 8);
        }
    }

    // something that was there for part of the flight: show all of it or none of it
    void wholeObjects() {
        if (!whole) return;
        const auto overhead = [&](size_t i, const Candidate &q) {
            const View &v = views[q.view];
            const double x = cellX(i%cw), y = cellY(i/cw), dx = v.C[0] - x, dy = v.C[1] - y, dz = v.C[2] - cz[i];
            const double cos2 = dz*dz/(dx*dx + dy*dy + dz*dz);
            return (float)(cos2*cos2*v.R[8]*v.R[8]);
        };
        // cells where most photos agree, and the one from above shows something else
        cv::Mat disputed = cv::Mat::zeros(ch, cw, CV_8U);
        std::vector<int32_t> top(has.size(), -1), common(has.size(), -1);
        #pragma omp parallel for schedule(dynamic, 1024)
        for (int64_t i = 0; i < (int64_t)has.size(); ++i) {
            if (!has[i]) continue;
            const Candidate *c = &candidates[i*CANDIDATES];
            int seen[CANDIDATES], m = 0;
            for (int j = 0; j < CANDIDATES && c[j].view >= 0; ++j) if (!c[j].hidden) seen[m++] = j;
            if (m < 4) continue;
            int most = 0, center = 0; float best = -1;
            for (int a = 0; a < m; ++a) {
                int n = 0;
                for (int b = 0; b < m; ++b) n += differ(c[seen[a]], c[seen[b]]) <= SIMILAR;
                if (n > most) { most = n; center = seen[a]; }
                const float o = overhead(i, c[seen[a]]);
                if (o > best) { best = o; top[i] = seen[a]; }
            }
            common[i] = center;
            if (most*2 >= m && differ(c[top[i]], c[center]) > 2*SIMILAR) disputed.data[i] = 255;
        }
        // compact areas of the size of a vehicle, not the strips along the sides of things
        cv::Mat areas, labels, stats, centres;
        cv::morphologyEx(disputed, areas, cv::MORPH_CLOSE, cv::getStructuringElement(cv::MORPH_RECT, cv::Size(5, 5)));
        cv::morphologyEx(areas, areas, cv::MORPH_OPEN, cv::getStructuringElement(cv::MORPH_RECT, cv::Size(7, 7)));
        cv::dilate(areas, areas, cv::getStructuringElement(cv::MORPH_RECT, cv::Size(5, 5)));
        const int count = cv::connectedComponentsWithStats(areas, labels, stats, centres);
        std::vector<std::vector<int64_t>> cells(count);
        for (int64_t i = 0; i < (int64_t)has.size(); ++i) if (has[i] && labels.at<int>(i/cw, i%cw)) cells[labels.at<int>(i/cw, i%cw)].push_back(i);
        int kept = 0, removed = 0;
        for (int o = 1; o < count; ++o) {
            if (cells[o].size() < 80 || cells[o].size() > 2500) continue;
            // how many of the photos show what the one from above shows
            double presence = 0; int n = 0;
            std::map<int32_t, int> vote;
            for (int64_t i: cells[o]) {
                if (!disputed.data[i]) continue;
                const Candidate *c = &candidates[i*CANDIDATES], &t = c[top[i]], &b = c[common[i]];
                int like = 0, m = 0;
                for (int j = 0; j < CANDIDATES && c[j].view >= 0; ++j) if (!c[j].hidden) {
                    const bool shows = differ(c[j], t) < differ(c[j], b);
                    like += shows; ++m;
                    vote[c[j].view] += shows ? 1 : -1;
                }
                presence += (double)like/m; ++n;
            }
            if (!n) continue;
            presence /= n;
            const bool keep = presence >= PRESENCE;
            ++(keep ? kept : removed);
            for (int64_t i: cells[o]) {
                Candidate *c = &candidates[i*CANDIDATES];
                float best = 0;
                for (int j = 0; j < CANDIDATES && c[j].view >= 0; ++j) if (!c[j].hidden) {
                    const auto f = vote.find(c[j].view);
                    const bool shows = f != vote.end() && f->second > 0;
                    if (shows == keep) { c[j].quality = overhead(i, c[j]); c[j].outlier = 0; c[j].edge = 0; best = std::max(best, c[j].quality); }
                    else { c[j].quality = overhead(i, c[j])*OUTLIER; c[j].outlier = 1; }
                }
                if (best > 0) for (int j = 0; j < CANDIDATES && c[j].view >= 0; ++j) if (!c[j].hidden && !c[j].outlier)
                    c[j].quality *= (float)std::pow(c[j].quality/best, 8);
            }
        }
        std::printf("Whole objects: %d kept, %d removed\n", kept, removed);
    }

    // overhead photos, in large areas, that meet where they look alike
    void choose() {
        std::vector<float> top;
        for (size_t i = 0; i < has.size(); i += 7) if (has[i]) top.push_back(candidates[i*CANDIDATES].quality);
        if (top.empty()) throw std::runtime_error("No photo sees the surface");
        std::nth_element(top.begin(), top.begin() + (size_t)(top.size()*0.995), top.end());
        const float best = std::max(top[(size_t)(top.size()*0.995)], 1e-9f);
        const auto cost = [&](const Candidate *c) {
            if (!c) return 50.f;
            return c->quality < 1e-3f ? 20.f : std::max(0.f, 1 - c->quality/best) + (c->edge ? 1.f : 0.f);
        };
        label.assign(has.size(), -1);
        #pragma omp parallel for schedule(static)
        for (int64_t i = 0; i < (int64_t)has.size(); ++i) {
            if (!has[i]) continue;
            const Candidate *c = &candidates[i*CANDIDATES], *b = c;
            for (int k = 1; k < CANDIDATES && c[k].view >= 0; ++k) if (c[k].quality > b->quality) b = c + k;
            label[i] = b->view;
        }
        static const int DR[8] = {1, -1, 0, 0, 1, 1, -1, -1}, DC[8] = {0, 0, 1, -1, 1, -1, 1, -1};
        for (int sweep = 0; sweep < SWEEPS; ++sweep) {
            int64_t changes = 0;
            // cells updated at once are never neighbors
            for (int part = 0; part < 4; ++part) {
                #pragma omp parallel for schedule(static) reduction(+:changes)
                for (int r = part/2; r < ch; r += 2) for (int c = part%2; c < cw; c += 2) {
                    const size_t i = cell(r, c);
                    if (!has[i]) continue;
                    int32_t around[8]; bool differs = false; int n = 0; float w[8];
                    for (int k = 0; k < 8; ++k) {
                        const int rr = r + DR[k], cc = c + DC[k];
                        if (rr < 0 || cc < 0 || rr >= ch || cc >= cw) continue;
                        const int32_t l = label[cell(rr, cc)];
                        if (l < 0) continue;
                        around[n] = l; w[n++] = k < 4 ? 1.f : 0.7f; differs |= l != label[i];
                    }
                    if (!differs) continue;
                    const auto energy = [&](int32_t l) {
                        const Candidate *mine = find(i, l);
                        float e = cost(mine);
                        for (int k = 0; k < n; ++k) if (around[k] != l) {
                            const Candidate *theirs = find(i, around[k]);
                            float d = 75;
                            if (mine && theirs) { d = 0; for (int b = 0; b < 3; ++b) d = std::max(d, (float)std::abs(mine->color[b] - theirs->color[b])); }
                            e += w[k]*(0.35f + std::min(d/25, 3.f));
                        }
                        return e;
                    };
                    int32_t l = label[i]; float e = energy(l);
                    for (int k = 0; k < n; ++k) {
                        if (around[k] == label[i]) continue;
                        bool done = false;
                        for (int j = 0; j < k; ++j) done |= around[j] == around[k];
                        if (done) continue;
                        const float o = energy(around[k]);
                        if (o < e - 1e-4f) { e = o; l = around[k]; }
                    }
                    if (l != label[i]) { label[i] = l; ++changes; }
                }
            }
            if (!changes) break;
        }
    }

    // smooth corrections that make the photos meet without steps:
    // minimizes the sum of w (x_a - x_b + d)^2 for neighbor cells a, b
    void level() {
        const size_t n = has.size();
        std::vector<float> wx(n, 0), wy(n, 0);  // to the next cell of the row, of the column
        std::vector<cv::Vec3f> dx(n, cv::Vec3f(0, 0, 0)), dy(n, cv::Vec3f(0, 0, 0));
        const auto edge = [&](size_t a, size_t b, float &w, cv::Vec3f &d) {
            if (!has[a] || !has[b]) return;
            if (label[a] == label[b]) { w = LAMBDA; return; }
            const Candidate *aa = find(a, label[a]), *ab = find(a, label[b]), *ba = find(b, label[a]), *bb = find(b, label[b]);
            // only where both photos see the ground, not something that moved
            const auto good = [](const Candidate *p, const Candidate *q) { return p && q && !p->outlier && !q->outlier && !p->edge && !q->edge; };
            int m = 0;
            if (good(aa, ab)) { for (int k = 0; k < 3; ++k) d[k] += (float)aa->color[k] - ab->color[k]; ++m; }
            if (good(ba, bb)) { for (int k = 0; k < 3; ++k) d[k] += (float)ba->color[k] - bb->color[k]; ++m; }
            if (!m) { w = LAMBDA*0.1f; return; }
            d *= 1.f/m;
            // a large difference means different things in the two photos, not a different exposure
            const float s = std::max(std::abs(d[0]), std::max(std::abs(d[1]), std::abs(d[2])))/12;
            w = 1/(1 + s*s*s*s);
        };
        #pragma omp parallel for schedule(static)
        for (int r = 0; r < ch; ++r) for (int c = 0; c < cw; ++c) {
            const size_t i = cell(r, c);
            if (c + 1 < cw) edge(i, i + 1, wx[i], dx[i]);
            if (r + 1 < ch) edge(i, i + cw, wy[i], dy[i]);
        }
        const cv::Vec3f zero(0, 0, 0);
        std::vector<cv::Vec3f> x(n, zero), res(n, zero), p(n, zero), q(n, zero);
        std::vector<float> diag(n, 1);
        #pragma omp parallel for schedule(static)
        for (int r = 0; r < ch; ++r) for (int c = 0; c < cw; ++c) {
            const size_t i = cell(r, c);
            if (!has[i]) continue;
            float s = 1e-5f; cv::Vec3f b = zero;
            s += wx[i] + wy[i]; b -= dx[i]*wx[i] + dy[i]*wy[i];
            if (c) { s += wx[i-1]; b += dx[i-1]*wx[i-1]; }
            if (r) { s += wy[i-cw]; b += dy[i-cw]*wy[i-cw]; }
            diag[i] = s; res[i] = b;
        }
        typedef cv::Vec3d V;
        const auto rowSum = [&](const std::vector<cv::Vec3f> &a, const std::vector<cv::Vec3f> &b, bool scaled) {
            // by rows, so that the result doesn't depend on the number of threads
            std::vector<V> rows(ch, V(0, 0, 0));
            #pragma omp parallel for schedule(static)
            for (int r = 0; r < ch; ++r) for (int c = 0; c < cw; ++c) {
                const size_t i = cell(r, c);
                const double s = scaled ? 1.0/diag[i] : 1.0;
                for (int k = 0; k < 3; ++k) rows[r][k] += (double)a[i][k]*b[i][k]*s;
            }
            V t(0, 0, 0); for (const V &v: rows) t += v; return t;
        };
        for (size_t i = 0; i < n; ++i) p[i] = res[i]*(1/diag[i]);
        V rz = rowSum(res, res, true); const V start = rz;
        for (int it = 0; it < 300; ++it) {
            bool more = false;
            for (int k = 0; k < 3; ++k) more |= rz[k] > start[k]*1e-6 && rz[k] > 1e-9;
            if (!more) break;
            #pragma omp parallel for schedule(static)
            for (int r = 0; r < ch; ++r) for (int c = 0; c < cw; ++c) {
                const size_t i = cell(r, c);
                if (!has[i]) continue;
                cv::Vec3f v = p[i]*diag[i];
                if (c + 1 < cw) v -= p[i+1]*wx[i];
                if (r + 1 < ch) v -= p[i+cw]*wy[i];
                if (c) v -= p[i-1]*wx[i-1];
                if (r) v -= p[i-cw]*wy[i-cw];
                q[i] = v;
            }
            const V pq = rowSum(p, q, false);
            cv::Vec3f a; for (int k = 0; k < 3; ++k) a[k] = pq[k] > 0 ? (float)(rz[k]/pq[k]) : 0;
            #pragma omp parallel for schedule(static)
            for (int64_t i = 0; i < (int64_t)n; ++i) for (int k = 0; k < 3; ++k) { x[i][k] += a[k]*p[i][k]; res[i][k] -= a[k]*q[i][k]; }
            const V next = rowSum(res, res, true);
            cv::Vec3f b; for (int k = 0; k < 3; ++k) b[k] = rz[k] > 0 ? (float)(next[k]/rz[k]) : 0;
            rz = next;
            #pragma omp parallel for schedule(static)
            for (int64_t i = 0; i < (int64_t)n; ++i) for (int k = 0; k < 3; ++k) p[i][k] = res[i][k]/diag[i] + b[k]*p[i][k];
        }
        // keep the overall colors
        for (int k = 0; k < 3; ++k) {
            std::vector<float> v; v.reserve(n);
            for (size_t i = 0; i < n; ++i) if (has[i]) v.push_back(x[i][k]);
            std::nth_element(v.begin(), v.begin() + v.size()/2, v.end());
            const float m = v[v.size()/2];
            #pragma omp parallel for schedule(static)
            for (int64_t i = 0; i < (int64_t)n; ++i) x[i][k] -= m;
        }
        correction.swap(x);
    }

    // the area between the centers of four cells blends their photos
    void draw(int index, const std::vector<int32_t> &cells, std::vector<std::mutex> &locks) {
        if (cells.empty()) return;
        const View &v = views[index];
        const cv::Mat image = load(v);
        const int half = CELL/2;
        // blocks between centers that touch the cells of this photo; block (r, c) starts at the center of cell (r-1, c-1)
        std::vector<int64_t> blocks; blocks.reserve(cells.size()*5/4 + 4);
        const int bw = cw + 1;
        for (int32_t i: cells) {
            const int r = i/cw, c = i%cw;
            for (int a = 0; a < 2; ++a) for (int b = 0; b < 2; ++b) blocks.push_back((int64_t)(r + a)*bw + c + b);
        }
        std::sort(blocks.begin(), blocks.end()); blocks.erase(std::unique(blocks.begin(), blocks.end()), blocks.end());
        std::vector<uint16_t> out(CELL*CELL*4);
        for (int64_t block: blocks) {
            const int br = (int)(block/bw), bc = (int)(block%bw);
            const int y0 = br*CELL - half, x0 = bc*CELL - half;
            bool mine[4]; const cv::Vec3f *cor[4];
            for (int k = 0; k < 4; ++k) {
                const int r = std::min(std::max(br - 1 + k/2, 0), ch - 1), c = std::min(std::max(bc - 1 + k%2, 0), cw - 1);
                const size_t i = cell(r, c);
                mine[k] = label[i] == index; cor[k] = &correction[i];
            }
            std::fill(out.begin(), out.end(), (uint16_t)0);
            for (int y = 0; y < CELL; ++y) {
                const int py = y0 + y;
                if (py < 0 || py >= height) continue;
                const float b = (y + 0.5f)/CELL;
                const double wy = Y(py);
                for (int x = 0; x < CELL; ++x) {
                    const int px = x0 + x;
                    if (px < 0 || px >= width) continue;
                    const float a = (x + 0.5f)/CELL;
                    const float w[4] = {(1 - a)*(1 - b), a*(1 - b), (1 - a)*b, a*b};
                    float sum = 0; float add[3] = {0, 0, 0};
                    for (int k = 0; k < 4; ++k) if (mine[k]) { sum += w[k]; for (int j = 0; j < 3; ++j) add[j] += w[k]*(*cor[k])[j]; }
                    if (sum <= 0) continue;
                    const double wx = X(px);
                    double u, vv;
                    if (!v.project(wx, wy, surface.at(wx, wy), u, vv) || !v.toFile(u, vv, 0)) continue;
                    float color[3];
                    sample(image, u, vv, color);
                    uint16_t *o = &out[(y*CELL + x)*4];
                    for (int j = 0; j < 3; ++j) o[j] = (uint16_t)std::lround(std::min(std::max(color[j]*sum + add[j], 0.f), 255.f*sum)*128);
                    o[3] = (uint16_t)std::lround(sum*32768);
                }
            }
            std::lock_guard<std::mutex> lock(locks[br]);
            for (int y = 0; y < CELL; ++y) {
                const int py = y0 + y;
                if (py < 0 || py >= height) continue;
                for (int x = 0; x < CELL; ++x) {
                    const int px = x0 + x;
                    if (px < 0 || px >= width) continue;
                    const uint16_t *o = &out[(y*CELL + x)*4];
                    if (!o[3]) continue;
                    const size_t i = (size_t)py*width + px;
                    for (int j = 0; j < 3; ++j) acc[i*3 + j] += o[j];
                    weight[i] += o[3];
                }
            }
        }
    }

public:
    Ortho(const Surface &s, std::vector<View> &v, double resolution, double agree, bool objects):
            surface(s), views(v), gsd(1/resolution), agreement(agree), whole(objects) {
        xMin = s.x0; yMax = s.y0;
        width = (int)std::ceil(s.width*s.dx/gsd - 1e-6); height = (int)std::ceil(-s.height*s.dy/gsd - 1e-6);
        cw = (width + CELL - 1)/CELL; ch = (height + CELL - 1)/CELL;
        if ((int64_t)cw*ch > std::numeric_limits<int32_t>::max()) throw std::runtime_error("The orthophoto is too large");
    }

    void run() {
        std::printf("Orthophoto of %d x %d pixels, %zu photos\n", width, height, views.size());
        prepare();
        candidates.resize((size_t)cw*ch*CANDIDATES);
        std::vector<float> z;
        for (size_t i = 0; i < cz.size(); i += 5) if (has[i]) z.push_back(cz[i]);
        if (z.empty()) throw std::runtime_error("The surface model is empty");
        std::sort(z.begin(), z.end());
        const float top = (z[(size_t)((z.size() - 1)*0.999)] - z[(size_t)((z.size() - 1)*0.001)])*1.2f;
        timer("Surface");
        std::vector<std::mutex> locks(ch + 1);
        Errors errors;
        #pragma omp parallel for schedule(dynamic)
        for (int i = 0; i < (int)views.size(); ++i) errors.run([&] { look(i, top, locks); });
        errors.check();
        timer("Look at the photos");
        findOutliers(); refine(); wholeObjects(); choose();
        timer("Choose photos");
        level();
        timer("Even out colors");
        std::vector<std::vector<int32_t>> cells(views.size());
        for (size_t i = 0; i < label.size(); ++i) if (label[i] >= 0) cells[label[i]].push_back((int32_t)i);
        std::vector<Candidate>().swap(candidates);
        acc.assign((size_t)width*height*3, 0); weight.assign((size_t)width*height, 0);
        #pragma omp parallel for schedule(dynamic)
        for (int i = 0; i < (int)views.size(); ++i) errors.run([&] { draw(i, cells[i], locks); });
        errors.check();
        timer("Draw");
    }

    void save(const std::string &path, const std::string &srs, double east, double north, char **options) {
        GDALDriver *driver = GetGDALDriverManager()->GetDriverByName("GTiff");
        GDALDataset *d = driver->Create(path.c_str(), width, height, 4, GDT_Byte, options);
        if (!d) throw std::runtime_error("Cannot create " + path);
        double g[6] = {xMin + east, gsd, 0, yMax + north, 0, -gsd};
        d->SetGeoTransform(g);
        if (!srs.empty()) {
            OGRSpatialReference ref;
            if (ref.SetFromUserInput(srs.c_str()) == OGRERR_NONE) {
                char *wkt = nullptr; ref.exportToWkt(&wkt); d->SetProjection(wkt); CPLFree(wkt);
            }
        }
        for (int b = 1; b <= 4; ++b) d->GetRasterBand(b)->SetColorInterpretation(b == 4 ? GCI_AlphaBand : (GDALColorInterp)(GCI_RedBand + b - 1));
        const int rows = 1024;
        std::vector<uint8_t> strip((size_t)width*rows*4);
        bool ok = true;
        for (int y0 = 0; y0 < height && ok; y0 += rows) {
            const int n = std::min(rows, height - y0);
            #pragma omp parallel for schedule(static)
            for (int y = 0; y < n; ++y) for (int x = 0; x < width; ++x) {
                const size_t i = (size_t)(y0 + y)*width + x;
                uint8_t *o = &strip[((size_t)y*width + x)*4];
                const uint32_t w = weight[i];
                if (w < 16384) { o[0] = o[1] = o[2] = o[3] = 0; continue; }
                // the photos are read as BGR
                for (int k = 0; k < 3; ++k) o[k] = (uint8_t)std::min<uint32_t>(255, (acc[i*3 + 2 - k]*256u + w/2)/w);
                o[3] = 255;
            }
            ok = d->RasterIO(GF_Write, 0, y0, width, n, strip.data(), width, n, GDT_Byte, 4, nullptr, 4, (GSpacing)width*4, 1) == CE_None;
        }
        GDALClose(d);
        if (!ok) throw std::runtime_error("Cannot write " + path);
        timer("Save");
    }

    void corners(const std::string &path) const {
        std::ofstream f(path);
        f.setf(std::ios::scientific, std::ios::floatfield); f.precision(17);
        f << xMin << " " << yMax - height*gsd << " " << xMin + width*gsd << " " << yMax;
        if (!f) throw std::runtime_error("Cannot write " + path);
    }
};

}

int main(int argc, char **argv) {
    std::string views, dsm, out, corners, srs;
    double resolution = 0, east = 0, north = 0, agreement = 0.6;
    bool whole = false;
    char **options = nullptr;
    try {
        for (int i = 1; i < argc; ++i) {
            const std::string a = argv[i];
            if (i + 1 >= argc) throw std::runtime_error("Missing value for " + a);
            const std::string v = argv[++i];
            if (a == "-views") views = v;
            else if (a == "-dsm") dsm = v;
            else if (a == "-outputFile") out = v;
            else if (a == "-outputCornerFile") corners = v;
            else if (a == "-resolution") resolution = std::stod(v);
            else if (a == "-agreement") agreement = std::stod(v);
            else if (a == "-wholeObjects") whole = std::stoi(v) != 0;
            else if (a == "-utm_east_offset") east = std::stod(v);
            else if (a == "-utm_north_offset") north = std::stod(v);
            else if (a == "-a_srs") srs = v;
            else if (a == "-threads") omp_set_num_threads(std::max(1, std::stoi(v)));
            else if (a == "-co") options = CSLAddString(options, v.c_str());
            else throw std::runtime_error("Unknown option " + a);
        }
        if (views.empty() || dsm.empty() || out.empty() || !(resolution > 0))
            throw std::runtime_error("Usage: direct_orthophoto -views <list> -dsm <file> -outputFile <file> -resolution <pixels/m> "
                                     "[-outputCornerFile <file>] [-utm_east_offset <m>] [-utm_north_offset <m>] [-a_srs <srs>] [-agreement <0-1>] [-wholeObjects <0|1>] [-threads <n>] [-co <NAME=VALUE>]");
        GDALAllRegister();
        cv::setNumThreads(1);  // the photos are already processed in parallel
        omp_set_dynamic(0);
        const Surface surface(dsm);
        std::vector<View> list = readViews(views);
        Ortho ortho(surface, list, resolution, agreement, whole);
        ortho.run();
        ortho.save(out, srs, east, north, options);
        if (!corners.empty()) ortho.corners(corners);
    } catch (const std::exception &e) {
        std::cerr << "Error: " << e.what() << std::endl;
        return 1;
    }
    CSLDestroy(options);
    return 0;
}
