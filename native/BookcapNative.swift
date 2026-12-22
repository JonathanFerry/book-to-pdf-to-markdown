// bookcap-native — macOS helper for book-to-pdf-to-markdown.
//
// One compiled binary instead of upstream's per-call `swift -e` snippets
// (each of which recompiled Swift, ~1–3 s per window lookup).
//
// Subcommands (all print JSON on stdout; errors as {"error": "..."} on stderr, exit 1):
//   ocr <image> [--lang en-US,..] [--no-correction]     Vision OCR, lines + word boxes
//   ocr-batch                                            JSON lines on stdin {"image","out","lang"?}
//   normalize <in> <out> [--max-dim N] [--jpeg Q]        apply EXIF orientation, write PNG/JPEG
//   exif <image>                                         capture time, orientation, size
//   pdf <spec.json>                                      searchable PDF: page images + invisible OCR text
//   pdfcheck <pdf> [--find w1,w2,...]                    PDFKit (Preview's engine): pages, text, search
//   windows [--owner NAME] [--all]                       CGWindowList for an owner
//   frontmost                                            frontmost app bundle id / pid
//   session                                              lock / console / display sleep / TCC state
//   screens                                              display configuration
//   key --pid PID --code N [--shift] [--cmd] [--alt]     post ONE key press to ONE process
//   activate --pid PID                                   bring an app forward (no keystrokes)
//   ax-texts --pid PID [--max N]                         visible static texts of the focused window
//
// Nothing here bypasses platform protections: window capture is done by the
// system `screencapture` tool under the user's Screen Recording grant, and key
// events are delivered only to the process the caller names.

import AppKit
import ApplicationServices
import CoreGraphics
import CoreText
import Foundation
import ImageIO
import PDFKit
import UniformTypeIdentifiers
import Vision

// MARK: - JSON helpers

func emit(_ obj: Any) {
    let data = try! JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys])
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write("\n".data(using: .utf8)!)
}

func fail(_ message: String, code: Int32 = 1) -> Never {
    let data = try! JSONSerialization.data(withJSONObject: ["error": message], options: [])
    FileHandle.standardError.write(data)
    FileHandle.standardError.write("\n".data(using: .utf8)!)
    exit(code)
}

func argValue(_ args: [String], _ name: String) -> String? {
    if let i = args.firstIndex(of: name), i + 1 < args.count { return args[i + 1] }
    return nil
}

func round3(_ v: CGFloat) -> Double { (Double(v) * 1000).rounded() / 1000 }

// MARK: - Image loading

func loadCGImage(_ path: String, applyOrientation: Bool = true) -> (CGImage, [String: Any])? {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
    let props = (CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [String: Any]) ?? [:]
    if applyOrientation {
        let w = props[kCGImagePropertyPixelWidth as String] as? Int ?? 0
        let h = props[kCGImagePropertyPixelHeight as String] as? Int ?? 0
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: max(w, h, 1),
            kCGImageSourceShouldCacheImmediately: true,
        ]
        if let img = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) { return (img, props) }
    }
    guard let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
    return (img, props)
}

// MARK: - OCR

struct OCROptions {
    var revision: Int = 0          // 0 = the OS default (latest)
    var minHeight: Float = 0       // 0 = Vision's default minimum text height
}
var ocrOptions = OCROptions()

func parseOCROptions(_ args: [String]) {
    if let r = argValue(args, "--revision").flatMap(Int.init) { ocrOptions.revision = r }
    if let m = argValue(args, "--min-height").flatMap(Float.init) { ocrOptions.minHeight = m }
}

func ocrImage(_ path: String, languages: [String], correction: Bool) throws -> [String: Any] {
    guard let (cg, _) = loadCGImage(path, applyOrientation: false) else {
        throw NSError(domain: "ocr", code: 2, userInfo: [NSLocalizedDescriptionKey: "cannot decode image: \(path)"])
    }
    let W = CGFloat(cg.width), H = CGFloat(cg.height)
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    if ocrOptions.revision > 0 { request.revision = ocrOptions.revision }
    if ocrOptions.minHeight > 0 { request.minimumTextHeight = ocrOptions.minHeight }
    request.automaticallyDetectsLanguage = false
    request.recognitionLanguages = languages
    request.usesLanguageCorrection = correction
    let handler = VNImageRequestHandler(cgImage: cg, options: [:])
    try handler.perform([request])
    let observations = request.results ?? []

    // Vision boxes are normalized with a bottom-left origin; convert to pixel
    // boxes with a top-left origin, which is what every other stage uses.
    func pixBox(_ r: CGRect) -> [Double] {
        [round3(r.minX * W), round3((1 - r.maxY) * H), round3(r.width * W), round3(r.height * H)]
    }
    var lines: [[String: Any]] = []
    for obs in observations {
        let cands = obs.topCandidates(3)
        guard let best = cands.first else { continue }
        let s = best.string
        var words: [[String: Any]] = []
        // Split on whitespace so punctuation stays attached to its word (matches what a reader selects).
        var idx = s.startIndex
        while idx < s.endIndex {
            while idx < s.endIndex && s[idx].isWhitespace { idx = s.index(after: idx) }
            if idx >= s.endIndex { break }
            var end = idx
            while end < s.endIndex && !s[end].isWhitespace { end = s.index(after: end) }
            let range = idx..<end
            var box: [Double]? = nil
            if let rect = try? best.boundingBox(for: range) { box = pixBox(rect.boundingBox) }
            words.append(["text": String(s[range]), "box": box ?? pixBox(obs.boundingBox)])
            idx = end
        }
        let quad: [Double] = [
            round3(obs.topLeft.x * W), round3((1 - obs.topLeft.y) * H),
            round3(obs.topRight.x * W), round3((1 - obs.topRight.y) * H),
            round3(obs.bottomRight.x * W), round3((1 - obs.bottomRight.y) * H),
            round3(obs.bottomLeft.x * W), round3((1 - obs.bottomLeft.y) * H),
        ]
        var line: [String: Any] = [
            "text": s,
            "confidence": round3(CGFloat(best.confidence)),
            "box": pixBox(obs.boundingBox),
            "quad": quad,
            "words": words,
        ]
        if cands.count > 1 {
            line["alternatives"] = cands.dropFirst().map { ["text": $0.string, "confidence": round3(CGFloat($0.confidence))] }
        }
        lines.append(line)
    }
    return [
        "engine": "apple-vision",
        "revision": request.revision,
        "languages": languages,
        "language_correction": correction,
        "width": cg.width,
        "height": cg.height,
        "lines": lines,
    ]
}

func writeAtomically(_ data: Data, to path: String) throws {
    let url = URL(fileURLWithPath: path)
    let tmp = url.deletingLastPathComponent().appendingPathComponent(".\(url.lastPathComponent).tmp-\(getpid())")
    try data.write(to: tmp, options: [])
    let fd = open(tmp.path, O_RDONLY)
    if fd >= 0 { fsync(fd); close(fd) }
    if rename(tmp.path, url.path) != 0 {
        throw NSError(domain: "io", code: Int(errno), userInfo: [NSLocalizedDescriptionKey: "rename failed for \(path)"])
    }
}

func cmdOCR(_ args: [String]) {
    guard args.count >= 1 else { fail("usage: ocr <image> [--lang en-US] [--no-correction]") }
    let langs = (argValue(args, "--lang") ?? "en-US").split(separator: ",").map(String.init)
    do {
        parseOCROptions(args)
        emit(try ocrImage(args[0], languages: langs, correction: !args.contains("--no-correction")))
    } catch { fail(error.localizedDescription) }
}

func cmdOCRBatch(_ args: [String]) {
    // One Vision process for many pages: model load is paid once.
    let defaultLangs = (argValue(args, "--lang") ?? "en-US").split(separator: ",").map(String.init)
    let correction = !args.contains("--no-correction")
    parseOCROptions(args)
    while let line = readLine() {
        guard let d = line.data(using: .utf8),
              let job = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
              let image = job["image"] as? String, let out = job["out"] as? String else {
            emit(["ok": false, "error": "bad job line"]); continue
        }
        let langs = (job["lang"] as? String)?.split(separator: ",").map(String.init) ?? defaultLangs
        do {
            let result = try ocrImage(image, languages: langs, correction: correction)
            let data = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            try writeAtomically(data, to: out)
            emit(["ok": true, "image": image, "out": out, "lines": (result["lines"] as? [Any])?.count ?? 0])
        } catch {
            emit(["ok": false, "image": image, "error": error.localizedDescription])
        }
    }
}

// MARK: - Normalize / EXIF

func exifInfo(_ props: [String: Any]) -> [String: Any] {
    var info: [String: Any] = [:]
    info["width"] = props[kCGImagePropertyPixelWidth as String] as? Int ?? 0
    info["height"] = props[kCGImagePropertyPixelHeight as String] as? Int ?? 0
    info["orientation"] = props[kCGImagePropertyOrientation as String] as? Int ?? 1
    if let exif = props[kCGImagePropertyExifDictionary as String] as? [String: Any] {
        if let dt = exif[kCGImagePropertyExifDateTimeOriginal as String] as? String { info["datetime_original"] = dt }
        if let sub = exif[kCGImagePropertyExifSubsecTimeOriginal as String] as? String { info["subsec"] = sub }
    }
    if let tiff = props[kCGImagePropertyTIFFDictionary as String] as? [String: Any] {
        if let m = tiff[kCGImagePropertyTIFFModel as String] as? String { info["camera_model"] = m }
        if info["datetime_original"] == nil, let dt = tiff[kCGImagePropertyTIFFDateTime as String] as? String { info["datetime_tiff"] = dt }
    }
    return info
}

func cmdExif(_ args: [String]) {
    guard args.count >= 1, let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: args[0]) as CFURL, nil) else {
        fail("cannot read image")
    }
    let props = (CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [String: Any]) ?? [:]
    var info = exifInfo(props)
    info["type"] = (CGImageSourceGetType(src) as String?) ?? "unknown"
    emit(info)
}

func writeImage(_ img: CGImage, to path: String, jpegQuality: Double?) throws {
    let url = URL(fileURLWithPath: path)
    let tmp = url.deletingLastPathComponent().appendingPathComponent(".\(url.lastPathComponent).tmp-\(getpid())")
    let type = (jpegQuality != nil ? UTType.jpeg : UTType.png).identifier as CFString
    guard let dest = CGImageDestinationCreateWithURL(tmp as CFURL, type, 1, nil) else {
        throw NSError(domain: "img", code: 3, userInfo: [NSLocalizedDescriptionKey: "cannot create \(path)"])
    }
    var opts: [CFString: Any] = [:]
    if let q = jpegQuality { opts[kCGImageDestinationLossyCompressionQuality] = q }
    CGImageDestinationAddImage(dest, img, opts as CFDictionary)
    guard CGImageDestinationFinalize(dest) else {
        throw NSError(domain: "img", code: 4, userInfo: [NSLocalizedDescriptionKey: "cannot write \(path)"])
    }
    let fd = open(tmp.path, O_RDONLY); if fd >= 0 { fsync(fd); close(fd) }
    if rename(tmp.path, url.path) != 0 {
        throw NSError(domain: "io", code: Int(errno), userInfo: [NSLocalizedDescriptionKey: "rename failed"])
    }
}

func cmdNormalize(_ args: [String]) {
    guard args.count >= 2 else { fail("usage: normalize <in> <out> [--max-dim N] [--jpeg Q]") }
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: args[0]) as CFURL, nil) else { fail("cannot read \(args[0])") }
    let props = (CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [String: Any]) ?? [:]
    let w = props[kCGImagePropertyPixelWidth as String] as? Int ?? 0
    let h = props[kCGImagePropertyPixelHeight as String] as? Int ?? 0
    let maxDim = Int(argValue(args, "--max-dim") ?? "") ?? max(w, h)
    let opts: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,   // bakes in EXIF orientation
        kCGImageSourceThumbnailMaxPixelSize: max(1, min(maxDim, max(w, h))),
    ]
    guard let img = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { fail("cannot decode \(args[0])") }
    do {
        try writeImage(img, to: args[1], jpegQuality: argValue(args, "--jpeg").flatMap(Double.init))
    } catch { fail(error.localizedDescription) }
    var info = exifInfo(props)
    info["out_width"] = img.width
    info["out_height"] = img.height
    emit(info)
}

// MARK: - Searchable PDF

// spec: {"output": path, "title", "author", "subject", "keywords", "creator",
//        "image_format": "jpeg"|"png", "jpeg_quality": 0.85,
//        "pages": [{"image": path, "dpi": 144, "ocr": path|null, "text_only": false,
//                   "width_pt"?: n, "height_pt"?: n}]}
// The image fills the page; each OCR word is drawn in invisible text mode
// (PDF Tr 3) inside its box, scaled horizontally to the box width, so search
// hits and selections land on the visible word.
func drawInvisibleWords(_ ctx: CGContext, ocr: [String: Any], pageW: CGFloat, pageH: CGFloat, lineMode: Bool, trailingSpace: Bool) -> Int {
    let imgW = CGFloat((ocr["width"] as? Double) ?? Double(ocr["width"] as? Int ?? 1))
    let imgH = CGFloat((ocr["height"] as? Double) ?? Double(ocr["height"] as? Int ?? 1))
    let sx = pageW / max(imgW, 1), sy = pageH / max(imgH, 1)
    var count = 0
    ctx.saveGState()
    ctx.setTextDrawingMode(.invisible)
    for line in (ocr["lines"] as? [[String: Any]]) ?? [] {
        if (line["exclude_from_text_layer"] as? Bool) == true { continue }
        let lineBox = (line["box"] as? [Double]) ?? [0, 0, 0, 0]
        var words = (line["words"] as? [[String: Any]]) ?? []
        if lineMode || words.isEmpty, let t = line["text"] as? String { words = [["text": t, "box": lineBox]] }
        // A consistent font size per line (from the line height) keeps extracted lines intact.
        let lineHpt = CGFloat(lineBox[3]) * sy
        let fontSize = max(1.0, lineHpt * 0.92)
        let font = CTFontCreateWithName("Helvetica" as CFString, fontSize, nil)
        for (wi, word) in words.enumerated() {
            guard var text = word["text"] as? String, !text.isEmpty,
                  let b = word["box"] as? [Double], b.count == 4 else { continue }
            // Trailing space on all but the last word: extractors (pdftotext,
            // PDFKit, pypdf) then emit real spaces instead of guessing from gaps.
            let isLast = wi == words.count - 1
            if !isLast && trailingSpace { text += " " }
            let attr = NSAttributedString(string: text, attributes: [NSAttributedString.Key(kCTFontAttributeName as String): font])
            let ctLine = CTLineCreateWithAttributedString(attr)
            var ascent: CGFloat = 0, descent: CGFloat = 0, leading: CGFloat = 0
            let typoWidth = CGFloat(CTLineGetTypographicBounds(ctLine, &ascent, &descent, &leading))
            // Width to fill: the word box, plus the gap to the next word for the trailing space.
            var targetW = CGFloat(b[2]) * sx
            if !isLast && trailingSpace, let nb = words[wi + 1]["box"] as? [Double], nb.count == 4 {
                let gap = (CGFloat(nb[0]) - CGFloat(b[0] + b[2])) * sx
                if gap > 0 && gap < targetW * 3 + fontSize * 2 { targetW += gap }
            }
            guard typoWidth > 0, targetW > 0 else { continue }
            let hScale = targetW / typoWidth
            let x = CGFloat(b[0]) * sx
            // PDF y grows upward; OCR boxes are top-left origin.
            let boxBottom = pageH - CGFloat(lineBox[1] + lineBox[3]) * sy
            let baseline = boxBottom + descent * 0.8
            ctx.saveGState()
            ctx.textMatrix = CGAffineTransform(a: hScale, b: 0, c: 0, d: 1, tx: 0, ty: 0)
            ctx.textPosition = CGPoint(x: x, y: baseline)
            CTLineDraw(ctLine, ctx)
            ctx.restoreGState()
            count += 1
        }
    }
    ctx.restoreGState()
    return count
}

func cmdPDF(_ args: [String]) {
    guard args.count >= 1,
          let d = FileManager.default.contents(atPath: args[0]),
          let spec = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
          let output = spec["output"] as? String,
          let pages = spec["pages"] as? [[String: Any]] else { fail("usage: pdf <spec.json>") }
    var aux: [CFString: Any] = [kCGPDFContextCreator: (spec["creator"] as? String) ?? "book-to-pdf-to-markdown"]
    if let t = spec["title"] as? String { aux[kCGPDFContextTitle] = t }
    if let a = spec["author"] as? String { aux[kCGPDFContextAuthor] = a }
    if let s = spec["subject"] as? String { aux[kCGPDFContextSubject] = s }
    if let k = spec["keywords"] as? String { aux[kCGPDFContextKeywords] = k }
    let jpegQ = (spec["jpeg_quality"] as? Double) ?? 0.85
    let usePNG = (spec["image_format"] as? String) == "png"
    let outURL = URL(fileURLWithPath: output)
    let tmpURL = outURL.deletingLastPathComponent().appendingPathComponent(".\(outURL.lastPathComponent).tmp-\(getpid())")
    var defaultBox = CGRect(x: 0, y: 0, width: 612, height: 792)
    guard let ctx = CGContext(tmpURL as CFURL, mediaBox: &defaultBox, aux as CFDictionary) else { fail("cannot create PDF context") }
    var pageReports: [[String: Any]] = []
    for (i, p) in pages.enumerated() {
        let textOnly = (p["text_only"] as? Bool) ?? false
        var cg: CGImage? = nil
        var pxW: CGFloat = 0, pxH: CGFloat = 0
        if !textOnly {
            guard let imgPath = p["image"] as? String, let (img, _) = loadCGImage(imgPath, applyOrientation: false) else {
                fail("page \(i + 1): cannot decode image")
            }
            // Re-encode through ImageIO so Quartz embeds a compressed stream (DCT or Flate).
            let data = NSMutableData()
            let type = (usePNG ? UTType.png : UTType.jpeg).identifier as CFString
            if let dest = CGImageDestinationCreateWithData(data, type, 1, nil) {
                CGImageDestinationAddImage(dest, img, (usePNG ? [:] : [kCGImageDestinationLossyCompressionQuality: jpegQ]) as CFDictionary)
                CGImageDestinationFinalize(dest)
            }
            if let s = CGImageSourceCreateWithData(data, nil), let re = CGImageSourceCreateImageAtIndex(s, 0, nil) { cg = re } else { cg = img }
            pxW = CGFloat(img.width); pxH = CGFloat(img.height)
        }
        let dpi = CGFloat((p["dpi"] as? Double) ?? 144)
        let wPt = CGFloat((p["width_pt"] as? Double) ?? Double(pxW * 72 / dpi))
        let hPt = CGFloat((p["height_pt"] as? Double) ?? Double(pxH * 72 / dpi))
        var box = CGRect(x: 0, y: 0, width: wPt, height: hPt)
        let boxData = NSData(bytes: &box, length: MemoryLayout<CGRect>.size)
        ctx.beginPDFPage([kCGPDFContextMediaBox: boxData] as CFDictionary)
        if let cg = cg { ctx.draw(cg, in: box) }
        var words = 0
        if let ocrPath = p["ocr"] as? String, let od = FileManager.default.contents(atPath: ocrPath),
           let ocr = try? JSONSerialization.jsonObject(with: od) as? [String: Any] {
            words = drawInvisibleWords(ctx, ocr: ocr, pageW: wPt, pageH: hPt, lineMode: (spec["text_mode"] as? String) == "line", trailingSpace: (spec["trailing_space"] as? Bool) ?? true)
        }
        ctx.endPDFPage()
        pageReports.append(["page": i + 1, "words": words, "width_pt": round3(wPt), "height_pt": round3(hPt)])
    }
    ctx.closePDF()
    let fd = open(tmpURL.path, O_RDONLY); if fd >= 0 { fsync(fd); close(fd) }
    if rename(tmpURL.path, outURL.path) != 0 { fail("rename failed for \(output)") }
    emit(["output": output, "pages": pageReports])
}

func cmdPDFCheck(_ args: [String]) {
    guard args.count >= 1, let doc = PDFDocument(url: URL(fileURLWithPath: args[0])) else { fail("PDFKit cannot open the file") }
    var pagesText: [String] = []
    for i in 0..<doc.pageCount { pagesText.append(doc.page(at: i)?.string ?? "") }
    var finds: [[String: Any]] = []
    if let f = argValue(args, "--find") {
        for w in f.split(separator: "\u{1F}").map(String.init) where !w.isEmpty {
            let sels = doc.findString(w, withOptions: [.caseInsensitive])
            let pagesHit = sels.compactMap { $0.pages.first }.map { doc.index(for: $0) + 1 }
            finds.append(["query": w, "pages": Array(Set(pagesHit)).sorted()])
        }
    }
    let attrs = doc.documentAttributes ?? [:]
    emit([
        "page_count": doc.pageCount,
        "encrypted": doc.isEncrypted,
        "locked": doc.isLocked,
        "title": (attrs[PDFDocumentAttribute.titleAttribute] as? String) ?? "",
        "author": (attrs[PDFDocumentAttribute.authorAttribute] as? String) ?? "",
        "page_text": pagesText,
        "finds": finds,
    ])
}

// MARK: - Selection lines (what Preview selects: one rect per line, as PDFKit reports it)

func cmdPDFLines(_ args: [String]) {
    // pdflines <pdf> <out.json>: for every page, its size and PDFKit's selection lines (top-left
    // origin, points) with their text. Written to a file: a whole book is too large for one stdout line.
    guard args.count >= 2, let doc = PDFDocument(url: URL(fileURLWithPath: args[0])) else { fail("PDFKit cannot open the file") }
    var pages: [[String: Any]] = []
    for i in 0..<doc.pageCount {
        guard let page = doc.page(at: i) else { pages.append(["w": 0, "h": 0, "lines": []]); continue }
        let mb = page.bounds(for: .mediaBox)
        var lines: [[String: Any]] = []
        if let sel = page.selection(for: mb) {
            for l in sel.selectionsByLine() {
                let b = l.bounds(for: page)
                if b.width <= 0 || b.height <= 0 { continue }
                lines.append(["x": Double(b.minX - mb.minX), "y": Double(mb.maxY - b.maxY),
                              "w": Double(b.width), "h": Double(b.height), "text": l.string ?? ""])
            }
        }
        pages.append(["w": Double(mb.width), "h": Double(mb.height), "lines": lines])
    }
    let data = try! JSONSerialization.data(withJSONObject: ["pages": pages], options: [])
    try! data.write(to: URL(fileURLWithPath: args[1]))
    emit(["pages": doc.pageCount])
}

func cmdPDFText(_ args: [String]) {
    // pdftext <pdf> <out.json>: every page's text as Preview copies it (PDFKit's page string), in order.
    guard args.count >= 2, let doc = PDFDocument(url: URL(fileURLWithPath: args[0])) else { fail("PDFKit cannot open the file") }
    var pages: [String] = []
    for i in 0..<doc.pageCount { pages.append(doc.page(at: i)?.string ?? "") }
    let data = try! JSONSerialization.data(withJSONObject: ["pages": pages], options: [])
    try! data.write(to: URL(fileURLWithPath: args[1]))
    emit(["pages": doc.pageCount])
}

// MARK: - Spelling (flags only; never used to change text)

// The languages Vision's accurate text recognition reads on this Mac (they vary with the macOS version).
func cmdOCRLanguages() {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    let langs = (try? request.supportedRecognitionLanguages()) ?? []
    emit(["languages": langs])
}

func cmdSpell(_ args: [String]) {
    // Words on stdin, one per line; prints the ones macOS's spell checker does not know.
    let checker = NSSpellChecker.shared
    let lang = argValue(args, "--lang") ?? "en"
    var unknown: [String] = []
    while let w = readLine() {
        let word = w.trimmingCharacters(in: .whitespaces)
        if word.isEmpty { continue }
        let r = checker.checkSpelling(of: word, startingAt: 0, language: lang, wrap: false, inSpellDocumentWithTag: 0, wordCount: nil)
        if r.location != NSNotFound { unknown.append(word) }
    }
    emit(["unknown": unknown])
}

// MARK: - Windows, focus, session

func cmdWindows(_ args: [String]) {
    let owner = argValue(args, "--owner")
    let pidFilter = argValue(args, "--pid").flatMap(Int.init)
    let opts: CGWindowListOption = args.contains("--all") ? [.optionAll] : [.optionOnScreenOnly, .excludeDesktopElements]
    let list = (CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]]) ?? []
    var out: [[String: Any]] = []
    for w in list {
        let o = w[kCGWindowOwnerName as String] as? String ?? ""
        let pid = w[kCGWindowOwnerPID as String] as? Int ?? 0
        if let owner = owner, o != owner { continue }
        if let pf = pidFilter, pid != pf { continue }
        let b = w[kCGWindowBounds as String] as? [String: Any] ?? [:]
        out.append([
            "id": w[kCGWindowNumber as String] as? Int ?? 0,
            "owner": o,
            "pid": pid,
            "title": w[kCGWindowName as String] as? String ?? "",
            "layer": w[kCGWindowLayer as String] as? Int ?? 0,
            "alpha": w[kCGWindowAlpha as String] as? Double ?? 1,
            "onscreen": w[kCGWindowIsOnscreen as String] as? Bool ?? false,
            "sharing_state": w[kCGWindowSharingState as String] as? Int ?? -1,
            "bounds": [b["X"] as? Double ?? 0, b["Y"] as? Double ?? 0, b["Width"] as? Double ?? 0, b["Height"] as? Double ?? 0],
        ])
    }
    emit(["windows": out])
}

func cmdFrontmost() {
    guard let app = NSWorkspace.shared.frontmostApplication else { emit(["bundle_id": "", "pid": 0, "name": ""]); return }
    emit(["bundle_id": app.bundleIdentifier ?? "", "pid": Int(app.processIdentifier), "name": app.localizedName ?? ""])
}

func cmdSession() {
    let dict = (CGSessionCopyCurrentDictionary() as? [String: Any]) ?? [:]
    let lockedRaw = dict["CGSSessionScreenIsLocked"]
    let locked: Bool = (lockedRaw as? Bool) ?? (((lockedRaw as? Int) ?? 0) != 0)
    let onConsole = (dict[kCGSessionOnConsoleKey as String] as? Bool) ?? true
    emit([
        "screen_locked": locked,
        "on_console": onConsole,
        "display_asleep": CGDisplayIsAsleep(CGMainDisplayID()) != 0,
        "screen_capture_access": CGPreflightScreenCaptureAccess(),
        "accessibility_trusted": AXIsProcessTrusted(),
        "user": (dict[kCGSessionUserNameKey as String] as? String) ?? "",
    ])
}

func cmdScreens() {
    var out: [[String: Any]] = []
    for s in NSScreen.screens {
        let num = (s.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.intValue ?? 0
        let v = s.visibleFrame
        out.append(["id": num, "frame": [s.frame.origin.x, s.frame.origin.y, s.frame.width, s.frame.height],
                    "visible": [v.origin.x, v.origin.y, v.width, v.height], "scale": s.backingScaleFactor])
    }
    emit(["screens": out])
}

func cmdKey(_ args: [String]) {
    guard let pidS = argValue(args, "--pid"), let pid = pid_t(pidS),
          let codeS = argValue(args, "--code"), let code = CGKeyCode(codeS) else { fail("usage: key --pid PID --code N") }
    guard AXIsProcessTrusted() else { fail("accessibility permission not granted", code: 3) }
    var flags: CGEventFlags = []
    if args.contains("--shift") { flags.insert(.maskShift) }
    if args.contains("--cmd") { flags.insert(.maskCommand) }
    if args.contains("--alt") { flags.insert(.maskAlternate) }
    let src = CGEventSource(stateID: .hidSystemState)
    guard let down = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: true),
          let up = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: false) else { fail("cannot create key event") }
    down.flags = flags; up.flags = flags
    down.postToPid(pid)
    usleep(30_000)
    up.postToPid(pid)
    emit(["ok": true, "pid": Int(pid), "code": Int(code)])
}

func cmdActivate(_ args: [String]) {
    guard let pidS = argValue(args, "--pid"), let pid = pid_t(pidS),
          let app = NSRunningApplication(processIdentifier: pid) else { fail("no such process") }
    let ok = app.activate(options: [])
    emit(["ok": ok, "pid": Int(pid)])
}

func axString(_ el: AXUIElement, _ attr: String) -> String? {
    var v: CFTypeRef?
    guard AXUIElementCopyAttributeValue(el, attr as CFString, &v) == .success, let val = v else { return nil }
    if let s = val as? String { return s }
    if let n = val as? NSNumber { return n.stringValue }
    return nil
}

// The window to read: by title prefix (--window) when given, else the app's focused window. Reading the
// focused window is wrong when several books are open and another one is in front.
func axWindow(_ app: AXUIElement, _ args: [String]) -> AXUIElement? {
    if let prefix = argValue(args, "--window"), !prefix.isEmpty {
        var winsRef: CFTypeRef?
        AXUIElementCopyAttributeValue(app, kAXWindowsAttribute as CFString, &winsRef)
        for w in (winsRef as? [AXUIElement]) ?? [] where (axString(w, kAXTitleAttribute) ?? "").hasPrefix(prefix) {
            return w
        }
        return nil
    }
    var winRef: CFTypeRef?
    guard AXUIElementCopyAttributeValue(app, kAXFocusedWindowAttribute as CFString, &winRef) == .success, let win = winRef else { return nil }
    return (win as! AXUIElement)
}

func cmdAXTexts(_ args: [String]) {
    guard let pidS = argValue(args, "--pid"), let pid = pid_t(pidS) else { fail("usage: ax-texts --pid PID") }
    guard AXIsProcessTrusted() else { fail("accessibility permission not granted", code: 3) }
    let maxN = Int(argValue(args, "--max") ?? "400") ?? 400
    let app = AXUIElementCreateApplication(pid)
    guard let window = axWindow(app, args) else {
        emit(["window_title": "", "texts": []]); return
    }
    var texts: [[String: Any]] = []
    var queue: [(AXUIElement, Int)] = [(window, 0)]
    var visited = 0
    while !queue.isEmpty && visited < 4000 && texts.count < maxN {
        let (el, depth) = queue.removeFirst(); visited += 1
        let role = axString(el, kAXRoleAttribute) ?? ""
        if ["AXStaticText", "AXSlider", "AXValueIndicator", "AXProgressIndicator", "AXHeading"].contains(role) {
            let value = axString(el, kAXValueAttribute) ?? ""
            let desc = axString(el, kAXDescriptionAttribute) ?? ""
            let title = axString(el, kAXTitleAttribute) ?? ""
            if !(value.isEmpty && desc.isEmpty && title.isEmpty) {
                // the box tells a line printed twice on the page from one element listed twice
                texts.append(["role": role, "value": value, "description": desc, "title": title,
                              "position": axPointSize(el, kAXPositionAttribute) ?? [], "size": axPointSize(el, kAXSizeAttribute) ?? []])
            }
        }
        if depth < 12 {
            var kids: CFTypeRef?
            if AXUIElementCopyAttributeValue(el, kAXChildrenAttribute as CFString, &kids) == .success, let arr = kids as? [AXUIElement] {
                for k in arr { queue.append((k, depth + 1)) }
            }
        }
    }
    emit(["window_title": axString(window, kAXTitleAttribute) ?? "", "texts": texts])
}

func axPointSize(_ el: AXUIElement, _ attr: String) -> [Double]? {
    var v: CFTypeRef?
    guard AXUIElementCopyAttributeValue(el, attr as CFString, &v) == .success, let val = v,
          CFGetTypeID(val) == AXValueGetTypeID() else { return nil }
    let ax = val as! AXValue
    var pt = CGPoint.zero; var sz = CGSize.zero
    if AXValueGetValue(ax, .cgPoint, &pt) { return [Double(pt.x), Double(pt.y)] }
    if AXValueGetValue(ax, .cgSize, &sz) { return [Double(sz.width), Double(sz.height)] }
    return nil
}

func axAllText(_ el: AXUIElement, _ depth: Int = 0) -> String {
    var out = axString(el, kAXValueAttribute) ?? ""
    if out.isEmpty { out = axString(el, kAXTitleAttribute) ?? "" }
    if depth < 4 {
        var kids: CFTypeRef?
        if AXUIElementCopyAttributeValue(el, kAXChildrenAttribute as CFString, &kids) == .success, let arr = kids as? [AXUIElement] {
            for k in arr { out += axAllText(k, depth + 1) }
        }
    }
    return out
}

// Links on the reader's visible page: URL (external, mailto, or the book's own internal href),
// visible text, and screen frame (global top-left points), for carrying links into the PDF.
func cmdAXLinks(_ args: [String]) {
    guard let pidS = argValue(args, "--pid"), let pid = pid_t(pidS) else { fail("usage: ax-links --pid PID") }
    guard AXIsProcessTrusted() else { fail("accessibility permission not granted", code: 3) }
    let app = AXUIElementCreateApplication(pid)
    guard let win = axWindow(app, args) else {
        emit(["links": []]); return
    }
    var links: [[String: Any]] = []
    var queue: [(AXUIElement, Int)] = [(win, 0)]
    var visited = 0
    while !queue.isEmpty && visited < 6000 {
        let (el, depth) = queue.removeFirst(); visited += 1
        let role = axString(el, kAXRoleAttribute) ?? ""
        if role == "AXLink" {
            var u: CFTypeRef?
            var url = ""
            if AXUIElementCopyAttributeValue(el, kAXURLAttribute as CFString, &u) == .success, let uu = u {
                if let nu = uu as? URL { url = nu.absoluteString } else if let s = uu as? String { url = s }
            }
            var names: CFArray?
            var attrs: [String: String] = [:]
            if args.contains("--debug"), AXUIElementCopyAttributeNames(el, &names) == .success, let ns = names as? [String] {
                for n in ns { var v: CFTypeRef?; if AXUIElementCopyAttributeValue(el, n as CFString, &v) == .success, let vv = v { attrs[n] = String(describing: vv).prefix(120).description } }
            }
            links.append(["url": url, "attrs": attrs, "text": axAllText(el), "position": axPointSize(el, kAXPositionAttribute) ?? [],
                          "size": axPointSize(el, kAXSizeAttribute) ?? []])
            // no `continue`: Books nests a following link inside the previous one (every other contents
            // entry was being missed), so links inside a link are collected too
        }
        if depth < 14 {
            var kids: CFTypeRef?
            if AXUIElementCopyAttributeValue(el, kAXChildrenAttribute as CFString, &kids) == .success, let arr = kids as? [AXUIElement] {
                for k in arr { queue.append((k, depth + 1)) }
            }
        }
    }
    emit(["links": links])
}

// Pointer position in global top-left points (the same space as window bounds).
func cmdCursor() {
    let p = CGEvent(source: nil)?.location ?? .zero
    emit(["x": Double(p.x), "y": Double(p.y)])
}

func cmdMoveCursor(_ args: [String]) {
    guard let xs = argValue(args, "--x"), let ys = argValue(args, "--y"), let x = Double(xs), let y = Double(ys) else {
        fail("usage: move-cursor --x X --y Y")
    }
    // A real mouse-moved event (not a silent warp), so the app under the old position sees the
    // pointer leave and hides its hover toolbar.
    let pt = CGPoint(x: x, y: y)
    if let ev = CGEvent(mouseEventSource: CGEventSource(stateID: .hidSystemState), mouseType: .mouseMoved,
                        mouseCursorPosition: pt, mouseButton: .left) {
        ev.post(tap: .cghidEventTap)
    } else {
        CGWarpMouseCursorPosition(pt)
    }
    usleep(50_000)
    let p = CGEvent(source: nil)?.location ?? .zero
    emit(["x": Double(p.x), "y": Double(p.y)])
}

// Press a reader pop-up's Close button (e.g. Apple Books' end-of-book "Keep reading…" card): an
// AXButton described "Close" whose sibling's description contains --near. Only in the window whose
// title starts with --window. Never a key event.
func cmdAXDismiss(_ args: [String]) {
    guard let pidS = argValue(args, "--pid"), let pid = pid_t(pidS),
          let near = argValue(args, "--near") else { fail("usage: ax-dismiss --pid PID --near TEXT [--window PREFIX]") }
    guard AXIsProcessTrusted() else { fail("accessibility permission not granted", code: 3) }
    let prefix = argValue(args, "--window") ?? ""
    let app = AXUIElementCreateApplication(pid)
    var winsRef: CFTypeRef?
    AXUIElementCopyAttributeValue(app, kAXWindowsAttribute as CFString, &winsRef)
    var pressed: [String] = []
    for w in (winsRef as? [AXUIElement]) ?? [] {
        if !prefix.isEmpty && !(axString(w, kAXTitleAttribute) ?? "").hasPrefix(prefix) { continue }
        var q: [(AXUIElement, Int)] = [(w, 0)]
        var visited = 0
        while !q.isEmpty && visited < 6000 {
            let (e, d) = q.removeFirst(); visited += 1
            var kidsRef: CFTypeRef?
            guard d < 16, AXUIElementCopyAttributeValue(e, kAXChildrenAttribute as CFString, &kidsRef) == .success,
                  let kids = kidsRef as? [AXUIElement] else { continue }
            let descs = kids.map { (axString($0, kAXRoleAttribute) ?? "", axString($0, kAXDescriptionAttribute) ?? "") }
            if descs.contains(where: { $0.0 == "AXButton" && $0.1.lowercased().contains(near.lowercased()) }) {
                for (k, dsc) in zip(kids, descs) where dsc.0 == "AXButton" && dsc.1 == "Close" {
                    if AXUIElementPerformAction(k, kAXPressAction as CFString) == .success { pressed.append(near) }
                }
            }
            for k in kids { q.append((k, d + 1)) }
        }
    }
    emit(["pressed": pressed.count])
}

// MARK: - main

let argv = Array(CommandLine.arguments.dropFirst())
guard let cmd = argv.first else { fail("usage: bookcap-native <command> ...") }
let rest = Array(argv.dropFirst())
switch cmd {
case "ocr": cmdOCR(rest)
case "ocr-batch": cmdOCRBatch(rest)
case "normalize": cmdNormalize(rest)
case "exif": cmdExif(rest)
case "pdf": cmdPDF(rest)
case "pdfcheck": cmdPDFCheck(rest)
case "pdflines": cmdPDFLines(rest)
case "pdftext": cmdPDFText(rest)
case "windows": cmdWindows(rest)
case "frontmost": cmdFrontmost()
case "session": cmdSession()
case "screens": cmdScreens()
case "key": cmdKey(rest)
case "activate": cmdActivate(rest)
case "ax-texts": cmdAXTexts(rest)
case "ax-links": cmdAXLinks(rest)
case "cursor": cmdCursor()
case "ax-dismiss": cmdAXDismiss(rest)
case "move-cursor": cmdMoveCursor(rest)
case "spell": cmdSpell(rest)
case "ocr-languages": cmdOCRLanguages()
case "version": emit(["version": "1.0.0"])
default: fail("unknown command \(cmd)")
}
