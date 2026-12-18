// Receives a re-encoded upright PNG on stdin. The source path never enters a command line.
import Foundation
import Vision

let bytes = FileHandle.standardInput.readDataToEndOfFile()
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.usesLanguageCorrection = false
try VNImageRequestHandler(data: bytes, options: [:]).perform([request])
let rows: [[String: Any]] = (request.results ?? []).prefix(512).compactMap { item in
    guard let top = item.topCandidates(1).first else { return nil }
    let box = item.boundingBox
    return [
        "text": top.string,
        "confidence": Double(top.confidence),
        "regionNormalized": [box.minX, 1.0 - box.maxY, box.width, box.height]
    ]
}
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: rows))
