package src.web;

import java.util.*;

final class Json {
    private Json() {}
    static Map<String, Object> fields(Object... kv) {
        Map<String,Object> map = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) map.put((String)kv[i], kv[i+1]);
        return map;
    }

    static String encode(Object value) {
        if (value == null || value instanceof Number || value instanceof Boolean) return String.valueOf(value);
        if (value instanceof Map<?,?> map) {
            var out = new StringJoiner(",", "{", "}");
            map.forEach((k,v) -> out.add(encode(k) + ":" + encode(v)));
            return out.toString();
        }
        if (value instanceof Collection<?> items) {
            var out = new StringJoiner(",", "[", "]");
            for (Object v : items) out.add(encode(v));
            return out.toString();
        }
        var out = new StringBuilder("\"");
        for (char ch : value.toString().toCharArray()) {
            if (ch == '"' || ch == '\\') out.append('\\').append(ch);
            else if (ch < 32) out.append(String.format("\\u%04x",(int)ch));
            else out.append(ch);
        }
        return out.append('"').toString();
    }
}
