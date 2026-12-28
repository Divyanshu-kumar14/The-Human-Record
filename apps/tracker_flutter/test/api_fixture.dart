import 'package:http/http.dart' as http;

const compatibleHeaders = {
  'content-type': 'application/json',
  'x-tracker-api-version': '1',
  'x-tracker-environment': 'demo',
};

http.Response apiResponse(String body, int status) =>
    http.Response(body, status, headers: compatibleHeaders);
