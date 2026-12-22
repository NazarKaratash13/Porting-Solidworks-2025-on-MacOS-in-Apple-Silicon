//! A bounds-checked little-endian reader. Positions are kept for error messages.

#[derive(Debug, Clone)]
pub struct Bad {
    pub what: &'static str,
    pub at: usize,
}

impl std::fmt::Display for Bad {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} at byte {}", self.what, self.at)
    }
}

pub type Res<T> = Result<T, Bad>;
pub type P3 = [f64; 3];

#[derive(Clone)]
pub struct Reader<'a> {
    pub data: &'a [u8],
    pub pos: usize,
}

impl<'a> Reader<'a> {
    pub fn at(data: &'a [u8], pos: usize) -> Self {
        Reader { data, pos }
    }

    pub fn bad<T>(&self, what: &'static str) -> Res<T> {
        Err(Bad { what, at: self.pos })
    }

    pub fn left(&self) -> usize {
        self.data.len().saturating_sub(self.pos)
    }

    pub fn bytes(&mut self, n: usize) -> Res<&'a [u8]> {
        if n > self.left() {
            return self.bad("unexpected end");
        }
        let slice = &self.data[self.pos..self.pos + n];
        self.pos += n;
        Ok(slice)
    }

    pub fn skip(&mut self, n: usize) -> Res<()> {
        self.bytes(n).map(|_| ())
    }

    fn array<const N: usize>(&mut self) -> Res<[u8; N]> {
        let mut out = [0; N];
        out.copy_from_slice(self.bytes(N)?);
        Ok(out)
    }

    pub fn u8(&mut self) -> Res<u8> {
        Ok(self.array::<1>()?[0])
    }
    pub fn u16(&mut self) -> Res<u16> {
        Ok(u16::from_le_bytes(self.array()?))
    }
    pub fn u32(&mut self) -> Res<u32> {
        Ok(u32::from_le_bytes(self.array()?))
    }
    pub fn i32(&mut self) -> Res<i32> {
        Ok(i32::from_le_bytes(self.array()?))
    }
    pub fn f32(&mut self) -> Res<f32> {
        Ok(f32::from_le_bytes(self.array()?))
    }

    /// A finite double.
    pub fn f64(&mut self) -> Res<f64> {
        let v = f64::from_le_bytes(self.array()?);
        if v.is_finite() {
            Ok(v)
        } else {
            self.bad("not a number")
        }
    }

    pub fn f64s<const N: usize>(&mut self) -> Res<[f64; N]> {
        let mut out = [0.0; N];
        for v in &mut out {
            *v = self.f64()?;
        }
        Ok(out)
    }

    pub fn point(&mut self) -> Res<P3> {
        self.f64s()
    }

    /// `n` items of `size` bytes each must fit into the rest of the data, so a wrong count cannot reserve memory.
    pub fn count(&self, n: u32, size: usize, what: &'static str) -> Res<usize> {
        match (n as usize).checked_mul(size) {
            Some(total) if total <= self.left() => Ok(n as usize),
            _ => self.bad(what),
        }
    }

    pub fn points(&mut self, n: u32) -> Res<Vec<P3>> {
        let n = self.count(n, 24, "too many points")?;
        (0..n).map(|_| self.point()).collect()
    }

    pub fn points_f32(&mut self, n: u32) -> Res<Vec<P3>> {
        let n = self.count(n, 12, "too many points")?;
        let mut value = || self.f32().map(f64::from);
        (0..n).map(|_| Ok([value()?, value()?, value()?])).collect()
    }

    /// An MFC Unicode string: `ff fe ff`, length, UTF-16LE.
    pub fn string(&mut self) -> Res<String> {
        if self.data.get(self.pos..self.pos + 3) != Some(&[0xff, 0xfe, 0xff]) {
            return self.bad("no string");
        }
        self.pos += 3;
        let mut n = self.u8()? as usize;
        if n == 0xff {
            n = self.u16()? as usize;
            if n == 0xffff {
                n = self.u32()? as usize;
            }
        }
        let n = self.count(n.min(u32::MAX as usize) as u32, 2, "string too long")?;
        let units: Vec<u16> = self
            .bytes(2 * n)?
            .as_chunks::<2>()
            .0
            .iter()
            .map(|c| u16::from_le_bytes(*c))
            .collect();
        Ok(String::from_utf16_lossy(&units))
    }

    pub fn at_string(&self) -> bool {
        self.data.get(self.pos..self.pos + 3) == Some(&[0xff, 0xfe, 0xff])
    }

    /// An MFC class tag: the class name the first time, a back reference later. Returns the name when present.
    pub fn class_tag(&mut self) -> Res<Option<&'a [u8]>> {
        match self.u16()? {
            0xffff => {
                self.u16()?;
                let n = self.u16()? as usize;
                Ok(Some(self.bytes(n)?))
            }
            tag if tag & 0x8000 != 0 => Ok(None),
            _ => self.bad("no class tag"),
        }
    }
}
