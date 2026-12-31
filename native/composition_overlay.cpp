// Static warning surfaces rendered by Direct2D and composed by Windows.
// All resources, including the HWND passed by the desktop helper, belong to this process.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <dcomp.h>
#include <d2d1.h>
#include <dwrite.h>
#include <wrl/client.h>

#include <cwchar>
#include <memory>
#include <new>

using Microsoft::WRL::ComPtr;

namespace {
constexpr unsigned MaxSurfaceSize = 8192;

struct NoticeColors {
    unsigned background;
    unsigned accent;
    unsigned detail;
    unsigned title = 0xF6FBF7;
};

constexpr NoticeColors NoticePalettes[] = {
    {0x162C27, 0xA4E3B9, 0xCBDDD2},
    {0x861F2D, 0xFFA9AF, 0xFFE4E7},
    {0x8B3D08, 0xFFB368, 0xFFF2DD},
    {0xDCEEFF, 0x153C60, 0x24475E, 0x153C60},
    {0xE6F5CF, 0x29491C, 0x354F2C, 0x29491C},
    {0xFBE3E6, 0x78232E, 0x5F2931, 0x78232E},
    {0xFFEBD6, 0x743D0C, 0x59361F, 0x743D0C},
    {0xECEDF0, 0x293849, 0x394552, 0x293849},
};

struct Renderer {
    ComPtr<ID3D11Device> graphics;
    ComPtr<IDCompositionDevice> composition;
    ComPtr<IDCompositionTarget> target;
    ComPtr<IDCompositionVisual> visual;
    ComPtr<ID2D1Factory> drawing;
    ComPtr<IDWriteFactory> text;
    ComPtr<IDCompositionSurface> surface;
    unsigned surfaceWidth = 0;
    unsigned surfaceHeight = 0;

    HRESULT Initialize(HWND window) {
        constexpr unsigned flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT;
        HRESULT status = D3D11CreateDevice(
            nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, flags, nullptr, 0,
            D3D11_SDK_VERSION, graphics.GetAddressOf(), nullptr, nullptr
        );
        if (FAILED(status)) {
            status = D3D11CreateDevice(
                nullptr, D3D_DRIVER_TYPE_WARP, nullptr, flags, nullptr, 0,
                D3D11_SDK_VERSION, graphics.ReleaseAndGetAddressOf(), nullptr, nullptr
            );
        }
        if (FAILED(status)) return status;

        ComPtr<IDXGIDevice> dxgi;
        status = graphics.As(&dxgi);
        if (FAILED(status)) return status;
        status = DCompositionCreateDevice(dxgi.Get(), IID_PPV_ARGS(composition.GetAddressOf()));
        if (FAILED(status)) return status;
        status = composition->CreateTargetForHwnd(window, TRUE, target.GetAddressOf());
        if (FAILED(status)) return status;
        status = composition->CreateVisual(visual.GetAddressOf());
        if (FAILED(status)) return status;
        status = target->SetRoot(visual.Get());
        if (FAILED(status)) return status;
        status = D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, drawing.GetAddressOf());
        if (FAILED(status)) return status;
        return DWriteCreateFactory(
            DWRITE_FACTORY_TYPE_SHARED, __uuidof(IDWriteFactory),
            reinterpret_cast<IUnknown**>(text.GetAddressOf())
        );
    }

    HRESULT EnsureSurface(unsigned width, unsigned height) {
        if (surface && width == surfaceWidth && height == surfaceHeight) return S_OK;
        ComPtr<IDCompositionSurface> replacement;
        HRESULT status = composition->CreateSurface(
            width, height, DXGI_FORMAT_B8G8R8A8_UNORM,
            DXGI_ALPHA_MODE_PREMULTIPLIED, replacement.GetAddressOf()
        );
        if (FAILED(status)) return status;
        status = visual->SetContent(replacement.Get());
        if (FAILED(status)) return status;
        surface = replacement;
        surfaceWidth = width;
        surfaceHeight = height;
        return S_OK;
    }

    HRESULT Render(
        unsigned width, unsigned height, float scale, const wchar_t* title, const wchar_t* detail,
        const NoticeColors& colors
    ) {
        HRESULT status = EnsureSurface(width, height);
        if (FAILED(status)) return status;

        ComPtr<IDXGISurface> drawingSurface;
        POINT offset{};
        status = surface->BeginDraw(nullptr, IID_PPV_ARGS(drawingSurface.GetAddressOf()), &offset);
        if (FAILED(status)) return status;

        status = DrawCard(drawingSurface.Get(), offset, width, height, scale, title, detail, colors);
        drawingSurface.Reset();
        const HRESULT endStatus = surface->EndDraw();
        if (FAILED(status)) return status;
        if (FAILED(endStatus)) return endStatus;
        return composition->Commit();
    }

    HRESULT DrawCard(
        IDXGISurface* drawingSurface, POINT offset, unsigned width, unsigned height, float scale,
        const wchar_t* title, const wchar_t* detail, const NoticeColors& colors
    ) {
        const auto properties = D2D1::RenderTargetProperties(
            D2D1_RENDER_TARGET_TYPE_DEFAULT,
            D2D1::PixelFormat(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_PREMULTIPLIED),
            96.0f, 96.0f
        );
        ComPtr<ID2D1RenderTarget> canvas;
        HRESULT status = drawing->CreateDxgiSurfaceRenderTarget(
            drawingSurface, &properties, canvas.GetAddressOf()
        );
        if (FAILED(status)) return status;

        ComPtr<IDWriteTextFormat> heading;
        status = text->CreateTextFormat(
            L"Segoe UI", nullptr, DWRITE_FONT_WEIGHT_BOLD, DWRITE_FONT_STYLE_NORMAL,
            DWRITE_FONT_STRETCH_NORMAL, 31.25f * scale, L"en-US", heading.GetAddressOf()
        );
        if (FAILED(status)) return status;
        ComPtr<IDWriteTextFormat> body;
        status = text->CreateTextFormat(
            L"Segoe UI", nullptr, DWRITE_FONT_WEIGHT_SEMI_BOLD, DWRITE_FONT_STYLE_NORMAL,
            DWRITE_FONT_STRETCH_NORMAL, 20.0f * scale, L"en-US", body.GetAddressOf()
        );
        if (FAILED(status)) return status;
        heading->SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP);

        ComPtr<ID2D1SolidColorBrush> brush;
        status = canvas->CreateSolidColorBrush(
            D2D1::ColorF(colors.background, 0.98f), brush.GetAddressOf()
        );
        if (FAILED(status)) return status;

        const float x = static_cast<float>(offset.x);
        const float y = static_cast<float>(offset.y);
        const float right = x + static_cast<float>(width);
        const float bottom = y + static_cast<float>(height);
        const auto bounds = D2D1::RectF(x, y, right, bottom);
        const auto card = D2D1::RoundedRect(
            D2D1::RectF(x + 1, y + 1, right - 1, bottom - 1), 12.0f * scale, 12.0f * scale
        );

        canvas->BeginDraw();
        canvas->PushAxisAlignedClip(bounds, D2D1_ANTIALIAS_MODE_ALIASED);
        canvas->Clear(D2D1::ColorF(0, 0.0f));
        canvas->FillRoundedRectangle(card, brush.Get());
        brush->SetColor(D2D1::ColorF(colors.accent));
        canvas->DrawRoundedRectangle(card, brush.Get(), 1.5f * scale);

        const float padding = 27.5f * scale;
        const auto headingRect = D2D1::RectF(x + padding, y + 21 * scale, right - padding, y + 66 * scale);
        const auto detailRect = D2D1::RectF(x + padding, y + 72 * scale, right - padding, bottom - 10 * scale);
        brush->SetColor(D2D1::ColorF(colors.title));
        canvas->DrawText(title, static_cast<UINT32>(std::wcslen(title)), heading.Get(),
                         headingRect, brush.Get(), D2D1_DRAW_TEXT_OPTIONS_CLIP);
        brush->SetColor(D2D1::ColorF(colors.detail));
        canvas->DrawText(detail, static_cast<UINT32>(std::wcslen(detail)), body.Get(),
                         detailRect, brush.Get(), D2D1_DRAW_TEXT_OPTIONS_CLIP);
        canvas->PopAxisAlignedClip();
        return canvas->EndDraw();
    }
};
}  // namespace

extern "C" __declspec(dllexport) HRESULT WINAPI ScreenTimeCompositionCreate(HWND window, void** handle) {
    if (!handle) return E_POINTER;
    *handle = nullptr;
    if (!window) return E_INVALIDARG;
    std::unique_ptr<Renderer> renderer(new (std::nothrow) Renderer);
    if (!renderer) return E_OUTOFMEMORY;
    const HRESULT status = renderer->Initialize(window);
    if (SUCCEEDED(status)) *handle = renderer.release();
    return status;
}

extern "C" __declspec(dllexport) HRESULT WINAPI ScreenTimeCompositionDrawStatus(
    void* handle, unsigned width, unsigned height, unsigned dpi, const wchar_t* title, const wchar_t* detail,
    unsigned palette
) {
    if (!handle || !title || !detail) return E_POINTER;
    if (!width || !height || width > MaxSurfaceSize || height > MaxSurfaceSize || dpi < 48 || dpi > 768) {
        return E_INVALIDARG;
    }
    if (palette >= sizeof(NoticePalettes) / sizeof(NoticePalettes[0])) return E_INVALIDARG;
    return static_cast<Renderer*>(handle)->Render(width, height, dpi / 96.0f, title, detail, NoticePalettes[palette]);
}

extern "C" __declspec(dllexport) HRESULT WINAPI ScreenTimeCompositionDraw(
    void* handle, unsigned width, unsigned height, unsigned dpi, const wchar_t* title, const wchar_t* detail
) {
    return ScreenTimeCompositionDrawStatus(handle, width, height, dpi, title, detail, FALSE);
}

extern "C" __declspec(dllexport) void WINAPI ScreenTimeCompositionClose(void* handle) {
    delete static_cast<Renderer*>(handle);
}
