//! NTFS on-disk structures: boot sector, data runs, MFT records and the attributes the scanner needs.

pub const ROOT_RECORD: u64 = 5;
pub const EXTEND_RECORD: u64 = 11;
pub const FIRST_USER_RECORD: u64 = 16;

const ATTR_STANDARD_INFORMATION: u32 = 0x10;
const ATTR_FILE_NAME: u32 = 0x30;
const ATTR_DATA: u32 = 0x80;
const ATTR_REPARSE_POINT: u32 = 0xC0;
const ATTR_END: u32 = 0xFFFF_FFFF;

const NAMESPACE_DOS: u8 = 2;
const REF_MASK: u64 = 0x0000_FFFF_FFFF_FFFF;

fn u16le(b: &[u8], o: usize) -> u16 {
    u16::from_le_bytes([b[o], b[o + 1]])
}
fn u32le(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes(b[o..o + 4].try_into().unwrap())
}
fn u64le(b: &[u8], o: usize) -> u64 {
    u64::from_le_bytes(b[o..o + 8].try_into().unwrap())
}

#[derive(Debug, Clone, Copy)]
pub struct Boot {
    pub bytes_per_sector: u64,
    pub cluster_size: u64,
    pub mft_cluster: u64,
    pub record_size: u64,
}

pub fn parse_boot(b: &[u8]) -> Result<Boot, String> {
    if b.len() < 512 || &b[3..11] != b"NTFS    " {
        return Err("not an NTFS volume".into());
    }
    let bytes_per_sector = u16le(b, 0x0B) as u64;
    let spc = b[0x0D];
    let sectors_per_cluster = if spc > 0x80 {
        1u64 << (256 - spc as u32)
    } else {
        spc as u64
    };
    let cluster_size = bytes_per_sector * sectors_per_cluster;
    let raw = b[0x40] as i8;
    let record_size = if raw < 0 {
        1u64 << (-(raw as i32))
    } else {
        raw as u64 * cluster_size
    };
    if bytes_per_sector == 0 || cluster_size == 0 || record_size < 512 {
        return Err("invalid NTFS boot sector".into());
    }
    Ok(Boot {
        bytes_per_sector,
        cluster_size,
        mft_cluster: u64le(b, 0x30),
        record_size,
    })
}

/// Decode a data run list into (first cluster, cluster count) extents. Sparse runs are skipped.
pub fn parse_runs(b: &[u8]) -> Vec<(u64, u64)> {
    let mut out = Vec::new();
    let (mut i, mut lcn) = (0usize, 0i64);
    while i < b.len() && b[i] != 0 {
        let len_size = (b[i] & 0x0F) as usize;
        let off_size = (b[i] >> 4) as usize;
        i += 1;
        if len_size == 0 || len_size > 8 || off_size > 8 || i + len_size + off_size > b.len() {
            break;
        }
        let mut len = 0u64;
        for k in 0..len_size {
            len |= (b[i + k] as u64) << (8 * k);
        }
        i += len_size;
        if off_size == 0 {
            continue; // sparse
        }
        let mut off = 0i64;
        for k in 0..off_size {
            off |= (b[i + k] as i64) << (8 * k);
        }
        let shift = 64 - 8 * off_size as u32;
        off = (off << shift) >> shift; // sign extend
        i += off_size;
        lcn = lcn.wrapping_add(off);
        out.push((lcn as u64, len));
    }
    out
}

/// Apply the update sequence array. Returns false if the record is torn or corrupt.
pub fn apply_fixups(rec: &mut [u8]) -> bool {
    if rec.len() < 48 || &rec[0..4] != b"FILE" {
        return false;
    }
    let off = u16le(rec, 4) as usize;
    let count = u16le(rec, 6) as usize;
    if count < 2 || off + 2 * count > rec.len() || !rec.len().is_multiple_of(count - 1) {
        return false;
    }
    // One fixup per stride: 512 bytes on most disks, but derived from the record so that
    // 4K-native layouts work too.
    let stride = rec.len() / (count - 1);
    let usn = [rec[off], rec[off + 1]];
    for i in 1..count {
        let end = i * stride - 2;
        if rec[end] != usn[0] || rec[end + 1] != usn[1] {
            return false;
        }
        rec[end] = rec[off + 2 * i];
        rec[end + 1] = rec[off + 2 * i + 1];
    }
    true
}

#[derive(Debug, Default, Clone)]
pub struct Name {
    pub parent: u64,
    pub name: String,
}

#[derive(Debug, Default)]
pub struct Record {
    pub base: u64,
    pub in_use: bool,
    pub is_dir: bool,
    pub attrs: u32,
    pub created: u64,
    pub modified: u64,
    pub names: Vec<Name>,
    pub size: Option<u64>,
    pub reparse_tag: u32,
}

/// Parse a fixed-up MFT record. `None` for unused or unreadable records.
pub fn parse_record(rec: &[u8]) -> Option<Record> {
    let flags = u16le(rec, 0x16);
    let mut r = Record {
        base: u64le(rec, 0x20) & REF_MASK,
        in_use: flags & 1 != 0,
        is_dir: flags & 2 != 0,
        ..Default::default()
    };
    if !r.in_use {
        return None;
    }
    let used = (u32le(rec, 0x18) as usize).min(rec.len());
    let mut p = u16le(rec, 0x14) as usize;
    while p + 16 <= used {
        let typ = u32le(rec, p);
        if typ == ATTR_END {
            break;
        }
        let len = u32le(rec, p + 4) as usize;
        if len < 16 || p + len > used {
            break;
        }
        let a = &rec[p..p + len];
        let resident = a[8] == 0;
        let named = a[9] != 0;
        let value = if resident && len >= 24 {
            let vlen = u32le(a, 0x10) as usize;
            let voff = u16le(a, 0x14) as usize;
            a.get(voff..voff + vlen)
        } else {
            None
        };
        match typ {
            ATTR_STANDARD_INFORMATION => {
                if let Some(v) = value.filter(|v| v.len() >= 0x24) {
                    r.created = u64le(v, 0x00);
                    r.modified = u64le(v, 0x08);
                    r.attrs = u32le(v, 0x20);
                }
            }
            ATTR_FILE_NAME => {
                if let Some(v) = value.filter(|v| v.len() >= 0x42) {
                    let n = v[0x40] as usize;
                    if v[0x41] != NAMESPACE_DOS && v.len() >= 0x42 + 2 * n {
                        let units: Vec<u16> = (0..n).map(|k| u16le(v, 0x42 + 2 * k)).collect();
                        r.names.push(Name {
                            parent: u64le(v, 0) & REF_MASK,
                            name: String::from_utf16_lossy(&units),
                        });
                    }
                }
            }
            ATTR_DATA if !named => {
                if resident {
                    r.size = Some(value.map_or(0, |v| v.len() as u64));
                } else if len >= 0x38 && u64le(a, 0x10) == 0 {
                    r.size = Some(u64le(a, 0x30)); // real size, from the extent that starts at VCN 0
                }
            }
            ATTR_REPARSE_POINT => {
                if let Some(v) = value.filter(|v| v.len() >= 4) {
                    r.reparse_tag = u32le(v, 0);
                }
            }
            _ => {}
        }
        p += len;
    }
    Some(r)
}

/// Unnamed $DATA run list of a record (used to locate the MFT itself).
pub fn data_runs(rec: &[u8]) -> Option<Vec<(u64, u64)>> {
    let used = (u32le(rec, 0x18) as usize).min(rec.len());
    let mut p = u16le(rec, 0x14) as usize;
    while p + 16 <= used {
        let typ = u32le(rec, p);
        let len = u32le(rec, p + 4) as usize;
        if typ == ATTR_END || len < 16 || p + len > used {
            break;
        }
        let a = &rec[p..p + len];
        if typ == ATTR_DATA && a[9] == 0 && a[8] != 0 {
            let off = u16le(a, 0x20) as usize;
            return a.get(off..).map(parse_runs);
        }
        p += len;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn runs_with_negative_and_sparse_offsets() {
        // 0x21: 1 length byte, 2 offset bytes. Second run goes back 0x10 clusters; third is sparse.
        let b = [
            0x21, 0x08, 0x00, 0x01, 0x21, 0x04, 0xF0, 0xFF, 0x01, 0x05, 0x00,
        ];
        assert_eq!(parse_runs(&b), vec![(0x100, 8), (0xF0, 4)]);
    }

    #[test]
    fn damaged_runs_do_not_panic() {
        for header in 0..=255u8 {
            let mut b = vec![0xFF; 40];
            b[0] = header;
            parse_runs(&b);
        }
    }

    #[test]
    fn boot_sector() {
        let mut b = vec![0u8; 512];
        b[3..11].copy_from_slice(b"NTFS    ");
        b[0x0B..0x0D].copy_from_slice(&512u16.to_le_bytes());
        b[0x0D] = 8;
        b[0x30..0x38].copy_from_slice(&786432u64.to_le_bytes());
        b[0x40] = 0xF6; // -10 -> 1024-byte records
        let boot = parse_boot(&b).unwrap();
        assert_eq!(
            (boot.cluster_size, boot.record_size, boot.mft_cluster),
            (4096, 1024, 786432)
        );
    }

    fn record_with(attrs: &[Vec<u8>], flags: u16) -> Vec<u8> {
        let mut r = vec![0u8; 1024];
        r[0..4].copy_from_slice(b"FILE");
        r[4..6].copy_from_slice(&0x30u16.to_le_bytes()); // update sequence array offset
        r[6..8].copy_from_slice(&3u16.to_le_bytes()); // 1 usn + 2 sectors
        r[0x14..0x16].copy_from_slice(&0x38u16.to_le_bytes());
        r[0x16..0x18].copy_from_slice(&flags.to_le_bytes());
        let mut p = 0x38;
        for a in attrs {
            r[p..p + a.len()].copy_from_slice(a);
            p += a.len();
        }
        r[p..p + 4].copy_from_slice(&ATTR_END.to_le_bytes());
        r[0x18..0x1C].copy_from_slice(&((p + 8) as u32).to_le_bytes());
        // usn = 0xABCD, original bytes at the end of each sector = 0x1111 / 0x2222
        r[0x30..0x36].copy_from_slice(&[0xCD, 0xAB, 0x11, 0x11, 0x22, 0x22]);
        r[510..512].copy_from_slice(&[0xCD, 0xAB]);
        r[1022..1024].copy_from_slice(&[0xCD, 0xAB]);
        r
    }

    fn resident(typ: u32, value: &[u8]) -> Vec<u8> {
        let len = (24 + value.len() + 7) & !7;
        let mut a = vec![0u8; len];
        a[0..4].copy_from_slice(&typ.to_le_bytes());
        a[4..8].copy_from_slice(&(len as u32).to_le_bytes());
        a[0x10..0x14].copy_from_slice(&(value.len() as u32).to_le_bytes());
        a[0x14..0x16].copy_from_slice(&24u16.to_le_bytes());
        a[24..24 + value.len()].copy_from_slice(value);
        a
    }

    fn file_name(parent: u64, ns: u8, name: &str) -> Vec<u8> {
        let units: Vec<u16> = name.encode_utf16().collect();
        let mut v = vec![0u8; 0x42 + 2 * units.len()];
        v[0..8].copy_from_slice(&(parent | (3 << 48)).to_le_bytes()); // sequence number in the high bits
        v[0x40] = units.len() as u8;
        v[0x41] = ns;
        for (k, u) in units.iter().enumerate() {
            v[0x42 + 2 * k..0x44 + 2 * k].copy_from_slice(&u.to_le_bytes());
        }
        resident(ATTR_FILE_NAME, &v)
    }

    #[test]
    fn record_names_size_and_fixups() {
        let mut nonres = vec![0u8; 0x48];
        nonres[0..4].copy_from_slice(&ATTR_DATA.to_le_bytes());
        nonres[4..8].copy_from_slice(&0x48u32.to_le_bytes());
        nonres[8] = 1;
        nonres[0x30..0x38].copy_from_slice(&5_000_000u64.to_le_bytes());
        let mut rec = record_with(
            &[
                file_name(42, 1, "Video.mp4"),
                file_name(42, NAMESPACE_DOS, "VIDEO~1.MP4"),
                nonres,
            ],
            1,
        );
        assert!(apply_fixups(&mut rec));
        assert_eq!(&rec[510..512], &[0x11, 0x11]);
        let r = parse_record(&rec).unwrap();
        assert_eq!(r.names.len(), 1, "DOS short names are skipped");
        assert_eq!(
            (r.names[0].parent, r.names[0].name.as_str()),
            (42, "Video.mp4")
        );
        assert_eq!(r.size, Some(5_000_000));
        assert!(!r.is_dir);
    }

    #[test]
    fn fixups_on_4k_records() {
        let mut r = vec![0u8; 4096];
        r[0..4].copy_from_slice(b"FILE");
        r[4..6].copy_from_slice(&0x30u16.to_le_bytes());
        r[6..8].copy_from_slice(&9u16.to_le_bytes()); // 1 usn + 8 strides of 512
        r[0x30..0x32].copy_from_slice(&[0x01, 0x02]);
        for i in 1..9 {
            r[i * 512 - 2..i * 512].copy_from_slice(&[0x01, 0x02]);
            r[0x30 + 2 * i] = i as u8;
        }
        assert!(apply_fixups(&mut r));
        assert_eq!(r[4094], 8);
    }

    #[test]
    fn torn_record_is_rejected() {
        let mut rec = record_with(&[], 1);
        rec[1022] = 0;
        assert!(!apply_fixups(&mut rec));
    }
}
