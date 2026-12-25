//! Late-bound COM (IDispatch) calls, the way a VBA macro talks to SOLIDWORKS.

use std::mem::ManuallyDrop;

use windows::core::{Interface, BSTR, GUID, HSTRING, PCWSTR};
use windows::Win32::Foundation::VARIANT_BOOL;
use windows::Win32::System::Com::{
    CLSIDFromProgID, CoCreateInstance, IDispatch, ITypeLib, CLSCTX_ALL, DISPATCH_FLAGS, DISPATCH_METHOD,
    DISPATCH_PROPERTYGET, DISPATCH_PROPERTYPUT, DISPPARAMS, EXCEPINFO, VAR_CONST,
};
use windows::Win32::System::Ole::{
    GetActiveObject, LoadTypeLibEx, SafeArrayGetElement, SafeArrayGetLBound, SafeArrayGetUBound, DISPID_PROPERTYPUT,
    REGKIND_NONE,
};
use windows::Win32::System::Variant::{
    VariantChangeType, VariantClear, VARENUM, VARIANT, VAR_CHANGE_FLAGS, VT_ARRAY, VT_BOOL, VT_BSTR, VT_DISPATCH,
    VT_I4, VT_I8, VT_R8, VT_VARIANT,
};

const LOCALE: u32 = 0x0400; // LOCALE_USER_DEFAULT

pub type Result<T> = std::result::Result<T, String>;

/// An argument for a late-bound call.
pub enum Arg<'a> {
    I(i32),
    F(f64),
    B(bool),
    S(&'a str),
    /// VBA's Nothing: an empty object argument (a callout, a selection data).
    Nothing,
    /// An object argument, such as the DocumentSpecification of OpenDoc7.
    D(&'a IDispatch),
    /// VBA's Empty: a variant argument left unset (the unused arrays of FeatureFillet3).
    Empty,
}

fn to_variant(arg: &Arg) -> VARIANT {
    let mut v = VARIANT::default();
    unsafe {
        let inner = &mut *v.Anonymous.Anonymous;
        match arg {
            Arg::I(x) => {
                inner.vt = VT_I4;
                inner.Anonymous.lVal = *x;
            }
            Arg::F(x) => {
                inner.vt = VT_R8;
                inner.Anonymous.dblVal = *x;
            }
            Arg::B(x) => {
                inner.vt = VT_BOOL;
                inner.Anonymous.boolVal = VARIANT_BOOL(if *x { -1 } else { 0 });
            }
            Arg::S(s) => {
                inner.vt = VT_BSTR;
                inner.Anonymous.bstrVal = ManuallyDrop::new(BSTR::from(*s));
            }
            Arg::Empty => {}
            Arg::Nothing => {
                inner.vt = VT_DISPATCH;
                inner.Anonymous.pdispVal = ManuallyDrop::new(None);
            }
            Arg::D(object) => {
                // The clone holds its own reference; VariantClear after the call releases it.
                inner.vt = VT_DISPATCH;
                inner.Anonymous.pdispVal = ManuallyDrop::new(Some((*object).clone()));
            }
        }
    }
    v
}

/// A returned value. Dropping it clears the VARIANT.
pub struct Value(pub VARIANT);

impl Drop for Value {
    fn drop(&mut self) {
        unsafe {
            let _ = VariantClear(&mut self.0);
        }
    }
}

impl Value {
    pub fn vt(&self) -> VARENUM {
        unsafe { self.0.Anonymous.Anonymous.vt }
    }

    fn changed(&self, vt: VARENUM) -> Option<VARIANT> {
        let mut out = VARIANT::default();
        unsafe { VariantChangeType(&mut out, &self.0, VAR_CHANGE_FLAGS(0), vt).ok().map(|_| out) }
    }

    pub fn i64(&self) -> Option<i64> {
        let v = self.changed(VT_I8)?;
        Some(unsafe { v.Anonymous.Anonymous.Anonymous.llVal })
    }

    pub fn f64(&self) -> Option<f64> {
        let v = self.changed(VT_R8)?;
        Some(unsafe { v.Anonymous.Anonymous.Anonymous.dblVal })
    }

    pub fn bool(&self) -> Option<bool> {
        let v = self.changed(VT_BOOL)?;
        Some(unsafe { v.Anonymous.Anonymous.Anonymous.boolVal.0 != 0 })
    }

    pub fn string(&self) -> Option<String> {
        let mut v = self.changed(VT_BSTR)?;
        let text = unsafe { v.Anonymous.Anonymous.Anonymous.bstrVal.to_string() };
        unsafe {
            let _ = VariantClear(&mut v);
        }
        Some(text)
    }

    pub fn dispatch(&self) -> Option<Disp> {
        if self.vt() != VT_DISPATCH {
            return None;
        }
        let pointer: &Option<IDispatch> = unsafe { &self.0.Anonymous.Anonymous.Anonymous.pdispVal };
        pointer.clone().map(Disp)
    }

    /// A one-dimensional SAFEARRAY of doubles or variants holding numbers.
    /// Number of elements of a returned array (0 for an empty answer).
    pub fn dispatch_count(&self) -> usize {
        let vt = self.vt();
        if vt.0 & VT_ARRAY.0 == 0 {
            return 0;
        }
        let array = unsafe { self.0.Anonymous.Anonymous.Anonymous.parray };
        if array.is_null() {
            return 0;
        }
        match unsafe { (SafeArrayGetLBound(array, 1), SafeArrayGetUBound(array, 1)) } {
            (Ok(low), Ok(high)) if high >= low => (high - low + 1) as usize,
            _ => 0,
        }
    }

    /// The texts of a returned array (the view names of a part).
    pub fn string_array(&self) -> Vec<String> {
        let vt = self.vt();
        let mut out = Vec::new();
        if vt.0 & VT_ARRAY.0 == 0 {
            return out;
        }
        let element = VARENUM(vt.0 & !VT_ARRAY.0);
        let array = unsafe { self.0.Anonymous.Anonymous.Anonymous.parray };
        if array.is_null() {
            return out;
        }
        let (Ok(low), Ok(high)) = (unsafe { (SafeArrayGetLBound(array, 1), SafeArrayGetUBound(array, 1)) }) else { return out };
        for i in low..=high.min(low + 4096) {
            if element == VT_BSTR {
                let mut item = BSTR::default();
                if unsafe { SafeArrayGetElement(array, &i, &mut item as *mut BSTR as *mut _) }.is_ok() {
                    out.push(item.to_string());
                }
            } else if element == VT_VARIANT {
                let mut item = VARIANT::default();
                if unsafe { SafeArrayGetElement(array, &i, &mut item as *mut VARIANT as *mut _) }.is_ok() {
                    out.extend(Value(item).string());
                }
            }
        }
        out
    }

    /// The objects of a returned array (the bodies of a part).
    pub fn disp_array(&self) -> Vec<Disp> {
        let vt = self.vt();
        let mut out = Vec::new();
        if vt.0 & VT_ARRAY.0 == 0 {
            return out;
        }
        let element = VARENUM(vt.0 & !VT_ARRAY.0);
        let array = unsafe { self.0.Anonymous.Anonymous.Anonymous.parray };
        if array.is_null() {
            return out;
        }
        let (Ok(low), Ok(high)) = (unsafe { (SafeArrayGetLBound(array, 1), SafeArrayGetUBound(array, 1)) }) else { return out };
        for i in low..=high.min(low + 4096) {
            if element == VT_DISPATCH {
                let mut item: Option<IDispatch> = None;
                if unsafe { SafeArrayGetElement(array, &i, &mut item as *mut _ as *mut _) }.is_ok() {
                    out.extend(item.map(Disp));
                }
            } else if element == VT_VARIANT {
                let mut item = VARIANT::default();
                if unsafe { SafeArrayGetElement(array, &i, &mut item as *mut VARIANT as *mut _) }.is_ok() {
                    out.extend(Value(item).dispatch());
                }
            }
        }
        out
    }

    pub fn f64_array(&self) -> Option<Vec<f64>> {
        let vt = self.vt();
        if vt.0 & VT_ARRAY.0 == 0 {
            return None;
        }
        let element = VARENUM(vt.0 & !VT_ARRAY.0);
        let array = unsafe { self.0.Anonymous.Anonymous.Anonymous.parray };
        if array.is_null() {
            return None;
        }
        let (low, high) = unsafe { (SafeArrayGetLBound(array, 1).ok()?, SafeArrayGetUBound(array, 1).ok()?) };
        let mut out = Vec::new();
        for i in low..=high.min(low + 4096) {
            if element == VT_R8 {
                let mut x = 0f64;
                unsafe { SafeArrayGetElement(array, &i, &mut x as *mut f64 as *mut _).ok()? };
                out.push(x);
            } else if element == VT_VARIANT {
                let mut item = VARIANT::default();
                unsafe { SafeArrayGetElement(array, &i, &mut item as *mut VARIANT as *mut _).ok()? };
                let value = Value(item);
                let mut as_f64 = value.changed(VT_R8)?;
                out.push(unsafe { as_f64.Anonymous.Anonymous.Anonymous.dblVal });
                unsafe {
                    let _ = VariantClear(&mut as_f64);
                }
            } else {
                return None;
            }
        }
        Some(out)
    }
}

#[derive(Clone)]
pub struct Disp(pub IDispatch);

impl Disp {
    fn id(&self, name: &str) -> Result<i32> {
        let wide: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
        let names = [PCWSTR(wide.as_ptr())];
        let mut id = 0i32;
        unsafe { self.0.GetIDsOfNames(&GUID::zeroed(), names.as_ptr(), 1, LOCALE, &mut id) }
            .map_err(|e| format!("{name}: no such member ({e})"))?;
        Ok(id)
    }

    fn invoke(&self, name: &str, flags: DISPATCH_FLAGS, args: &[Arg]) -> Result<Value> {
        let id = self.id(name)?;
        // DISPPARAMS lists arguments last to first.
        let mut variants: Vec<VARIANT> = args.iter().rev().map(to_variant).collect();
        let mut named = DISPID_PROPERTYPUT;
        let put = flags == DISPATCH_PROPERTYPUT;
        let params = DISPPARAMS {
            rgvarg: if variants.is_empty() { std::ptr::null_mut() } else { variants.as_mut_ptr() },
            rgdispidNamedArgs: if put { &mut named } else { std::ptr::null_mut() },
            cArgs: variants.len() as u32,
            cNamedArgs: if put { 1 } else { 0 },
        };
        let mut result = VARIANT::default();
        let mut exception = EXCEPINFO::default();
        let mut bad_arg = 0u32;
        let outcome = unsafe {
            self.0.Invoke(id, &GUID::zeroed(), LOCALE, flags, &params, Some(&mut result), Some(&mut exception), Some(&mut bad_arg))
        };
        for v in variants.iter_mut() {
            unsafe {
                let _ = VariantClear(v);
            }
        }
        match outcome {
            Ok(()) => Ok(Value(result)),
            Err(e) => {
                let description = exception.bstrDescription.to_string();
                Err(format!("{name}: {e} {description}").trim().to_string())
            }
        }
    }

    pub fn call(&self, name: &str, args: &[Arg]) -> Result<Value> {
        self.invoke(name, DISPATCH_METHOD | DISPATCH_PROPERTYGET, args)
    }

    pub fn get(&self, name: &str) -> Result<Value> {
        self.invoke(name, DISPATCH_PROPERTYGET | DISPATCH_METHOD, &[])
    }

    pub fn put(&self, name: &str, value: Arg) -> Result<()> {
        self.invoke(name, DISPATCH_PROPERTYPUT, &[value]).map(|_| ())
    }

    /// A property or method that returns another object.
    pub fn object(&self, name: &str, args: &[Arg]) -> Result<Disp> {
        self.call(name, args)?.dispatch().ok_or_else(|| format!("{name}: returned no object"))
    }
}

/// The running instance registered in the Running Object Table, like VBA's GetObject(, "...").
pub fn active(prog_id: &str) -> Result<Disp> {
    let clsid = unsafe { CLSIDFromProgID(&HSTRING::from(prog_id)) }.map_err(|e| format!("{prog_id} is not registered: {e}"))?;
    let mut unknown = None;
    unsafe { GetActiveObject(&clsid, None, &mut unknown) }.map_err(|e| format!("{prog_id} is not running: {e}"))?;
    let unknown = unknown.ok_or("no object")?;
    unknown.cast::<IDispatch>().map(Disp).map_err(|e| e.to_string())
}

pub fn create(prog_id: &str) -> Result<Disp> {
    let clsid = unsafe { CLSIDFromProgID(&HSTRING::from(prog_id)) }.map_err(|e| format!("{prog_id}: {e}"))?;
    unsafe { CoCreateInstance::<_, IDispatch>(&clsid, None, CLSCTX_ALL) }.map(Disp).map_err(|e| e.to_string())
}

/// Constants of one enumeration in a type library file, such as swCommands_e in swcommands.tlb.
pub fn enum_constants(path: &str, enum_name: &str) -> Result<Vec<(String, i32)>> {
    let library: ITypeLib = unsafe { LoadTypeLibEx(&HSTRING::from(path), REGKIND_NONE) }.map_err(|e| format!("{path}: {e}"))?;
    let count = unsafe { library.GetTypeInfoCount() };
    for index in 0..count {
        let mut name = BSTR::new();
        let mut context = 0u32;
        if unsafe { library.GetDocumentation(index as i32, Some(&mut name), None, &mut context, None) }.is_err()
            || !name.to_string().eq_ignore_ascii_case(enum_name)
        {
            continue;
        }
        let info = unsafe { library.GetTypeInfo(index) }.map_err(|e| e.to_string())?;
        let attributes = unsafe { info.GetTypeAttr() }.map_err(|e| e.to_string())?;
        let variables = unsafe { (*attributes).cVars };
        let mut out = Vec::new();
        for v in 0..variables as u32 {
            let Ok(description) = (unsafe { info.GetVarDesc(v) }) else { continue };
            unsafe {
                if (*description).varkind == VAR_CONST {
                    let raw = (*description).Anonymous.lpvarValue;
                    let mut member = BSTR::new();
                    let mut context = 0u32;
                    if !raw.is_null()
                        && info.GetDocumentation((*description).memid, Some(&mut member), None, &mut context, None).is_ok()
                    {
                        let mut copy = VARIANT::default();
                        if VariantChangeType(&mut copy, raw, VAR_CHANGE_FLAGS(0), VT_I4).is_ok() {
                            out.push((member.to_string(), copy.Anonymous.Anonymous.Anonymous.lVal));
                        }
                    }
                }
                info.ReleaseVarDesc(description);
            }
        }
        unsafe { info.ReleaseTypeAttr(attributes) };
        return Ok(out);
    }
    Err(format!("{enum_name} is not in {path}"))
}
