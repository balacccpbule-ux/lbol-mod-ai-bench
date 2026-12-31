using System.IO;
using System.Runtime.Serialization.Json;
using System.Text;

namespace KgNativeBridge
{
    public static class BridgeJson
    {
        static DataContractJsonSerializer Create<T>() =>
            new DataContractJsonSerializer(typeof(T), new DataContractJsonSerializerSettings { UseSimpleDictionaryFormat = true });

        public static string Serialize<T>(T value)
        {
            using var stream = new MemoryStream();
            Create<T>().WriteObject(stream, value);
            return Encoding.UTF8.GetString(stream.ToArray());
        }

        public static T Deserialize<T>(string json)
        {
            using var stream = new MemoryStream(Encoding.UTF8.GetBytes(json ?? ""));
            return (T)Create<T>().ReadObject(stream);
        }

        public static T Read<T>(string path) => Deserialize<T>(File.ReadAllText(path, Encoding.UTF8));

        public static void Write<T>(string path, T value) => File.WriteAllText(path, Serialize(value), Encoding.UTF8);
    }
}
