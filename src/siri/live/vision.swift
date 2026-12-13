// Local, single-frame inference. Input is tightly packed RGB24 on stdin.
import Foundation
import CoreGraphics
import Vision

guard CommandLine.arguments.count == 3,
      let width = Int(CommandLine.arguments[1]), let height = Int(CommandLine.arguments[2]),
      (16...640).contains(width), (16...480).contains(height) else { exit(2) }
let bytes = FileHandle.standardInput.readDataToEndOfFile()
guard bytes.count == width * height * 3,
      let provider = CGDataProvider(data: bytes as CFData),
      let frame = CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 24,
                          bytesPerRow: 3 * width, space: CGColorSpaceCreateDeviceRGB(),
                          bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.none.rawValue),
                          provider: provider, decode: nil, shouldInterpolate: false,
                          intent: .defaultIntent) else { exit(3) }

let handler = VNImageRequestHandler(cgImage: frame, options: [:])
let classify = VNClassifyImageRequest()
let read = VNRecognizeTextRequest()
read.recognitionLevel = .accurate
read.usesLanguageCorrection = false
do {
    try handler.perform([classify, read])
    let labels = (classify.results ?? []).filter { $0.confidence >= 0.35 }.prefix(4)
        .map { $0.identifier }
    let lines = (read.results ?? []).compactMap { $0.topCandidates(1).first }
        .filter { $0.confidence >= 0.55 }.prefix(8).map { $0.string }
    let result: [String: Any] = ["labels": labels,
                               "visible_text": String(lines.joined(separator: " ").prefix(512))]
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: result))
} catch {
    exit(4)
}
