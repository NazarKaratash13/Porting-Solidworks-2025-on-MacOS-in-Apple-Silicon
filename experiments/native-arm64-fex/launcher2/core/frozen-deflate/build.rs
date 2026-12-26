fn main() {
    println!("cargo:rerun-if-changed=src/frozen.c");
    println!("cargo:rerun-if-changed=zlib");
    cc::Build::new().file("src/frozen.c").include("zlib").warnings(false).opt_level(3).compile("frozen_deflate");
}
