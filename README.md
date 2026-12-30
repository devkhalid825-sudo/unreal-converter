# UnrealWeb CLI

Python 3.12+ with no pip dependencies. The build command wraps Epic RunUAT on Windows. It needs a trusted original project and a compatible Unreal installation. It cannot translate Windows executables or recover source from packaged content.

## Build

Use a copy of the project. Follow the [Epic Wasm setup guide](https://dev.epicgames.com/documentation/unreal-engine/packaging-your-project-for-webassembly) for UE 5.9, Visual Studio C++, Emscripten 6.0.10 and Blueprint-only project setup. Check project plugins and set your default map first. Run in PowerShell from this directory.

    $env:UE_ROOT = 'D:\Epic Games\UE_5.9'
    python unrealweb.py build 'D:\Showroom\Showroom.uproject' --dry-run
    python unrealweb.py build 'D:\Showroom\Showroom.uproject' --out dist

Dry run prints the planned command without testing SDK availability. The real command runs a Shipping cook. UAT can execute project code. Keep your original backups. The temporary archive including debug symbols is discarded after completion. Use the editor workflow below if you need to retain symbols.

## Already exported from Unreal Editor?

    python unrealweb.py check 'D:\Builds\Wasm'
    python unrealweb.py package 'D:\Builds\Wasm' --out dist
    python unrealweb.py preview dist

Open http://127.0.0.1:8800/ in Chrome. Ctrl+C stops preview. Use a fresh output name for each release. The output is a static folder and matching ZIP with index.html at its root. No conversion service or Python server is needed after deployment.

## Hosting

Review the entire output for private or unlicensed files before sharing. Upload only the contents of dist to a dedicated HTTPS origin. For AWS use private S3 behind CloudFront with origin access control. Set the following response headers and disable automatic compression of range responses.

    Cross-Origin-Opener-Policy: same-origin
    Cross-Origin-Embedder-Policy: require-corp
    Cross-Origin-Resource-Policy: same-origin
    Cache-Control: no-cache

Serve .wasm as application/wasm, .js as text/javascript, .json as application/json and .pak/.ucas/.utoc as application/octet-stream. Check byte range requests return 206 and exact raw bytes. Use Epic webdoctor.py against the live URL. Verify touch, movement, materials, event triggers, memory and frame rates on actual target devices.

## Test boundary

    python -m unittest -v

Tests cover fixture packaging, exclusions, HTTP ranges and a mocked UAT process. The small test module is not an Unreal application. No live Unreal build, Blueprint compatibility, visual optimization or cloud deployment has been verified. The web target is experimental. Browser rendering requires compatible client hardware.

## One-click publisher

Run python publisher.py from this directory and open http://127.0.0.1:8765/ on the same computer. Choose the ZIP made by the CLI or a zipped Wasm export. The uploader accepts a single web root at the top level or one folder down, up to 8 GiB compressed and expanded. Free disk space should exceed four times the expanded size. Local previews save releases and use temporary loopback links. Restarting stops the previews. The releases folder is ignored by Git.

For AWS use an existing AWS CLI profile with scoped S3 write access, a private bucket and a dedicated CloudFront hostname configured as above. Use a separate trusted domain from applications that hold login cookies. Set values before starting the publisher.

    $env:UEWEB_BUCKET = 'your-bucket'
    $env:UEWEB_DOMAIN = 'play.example.org'
    python publisher.py

Choose AWS and click Publish publicly. Each upload gets a random prefix. Assets are uploaded before index.html. The publisher checks the live page isolation headers. If checks fail, uploaded objects can still exist and incur charges. Review the prefix in S3. A random path is not access control. Do not expose the local dashboard to external users or upload untrusted submissions. The AWS branch has mock tests only. Shared hosting uses the generated ZIP manually.
After upload the publisher probes the MIME type and first raw byte range of each nonempty Wasm, PAK, UCAS and UTOC file. A probe does not verify the entire file or gameplay.
